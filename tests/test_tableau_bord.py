import os
from datetime import date
from decimal import Decimal

import core.bdd as bdd
import core.session as session
import modules.analyse.controles_compta_data as controles_data
import modules.analyse.tableau_bord_data as tdb_data
from modules.analyse.budget_data import definir_montant_budget
from modules.banque.banques_data import (
    COMPTE_GAIN_ECART_CAISSE,
    COMPTE_PERTE_ECART_CAISSE,
    calculer_solde_attendu_caisse,
    creer_ou_maj_compte_bancaire,
    definir_compte_principal,
    lister_comptes_bancaires,
    lister_historique_rapprochements_caisse,
    obtenir_compte_bancaire,
    obtenir_compte_principal,
    valider_rapprochement_caisse,
)
from modules.comptabilite.abonnements_data import creer_abonnement
from modules.tiers.tiers_data import (
    definir_echeance_mouvement,
    synchroniser_tiers_depuis_plan,
)
from tests.base_test import BaseComptaTestCase


class TestTableauBordEtControles(BaseComptaTestCase):
    """Tests unitaires du Tableau de bord (Menu 0), du compte principal et des contrôles comptables."""

    def _inserer_piece(
        self, annee: int, num_piece: int, date_op: str, libelle: str, lignes: list[tuple[str, float, float]]
    ) -> list[int]:
        """Insère une pièce comptable et retourne la liste des id_mouvement créés."""
        ids_mvt = []
        with bdd.connexion_bdd() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (?, ?, ?, ?);",
                (annee, num_piece, date_op, libelle),
            )
            id_op = cur.lastrowid
            for cpt, deb, cred in lignes:
                cur.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit) VALUES (?, ?, ?, ?);",
                    (id_op, cpt, deb, cred),
                )
                ids_mvt.append(cur.lastrowid)
            conn.commit()
        return ids_mvt

    def test_compte_bancaire_principal_exclusif_et_inactif(self):
        """Vérifie l'exclusivité du compte principal ★ et le refus sur un compte inactif."""
        self.inserer_compte_test("51200", "Banque Courante")
        self.inserer_compte_test("51210", "Livret A")

        ok1, msg1, id1 = creer_ou_maj_compte_bancaire(
            "BNP", "Courant", "FR7630006000011234567890189", ["51200"]
        )
        self.assertTrue(ok1, msg1)
        ok2, msg2, id2 = creer_ou_maj_compte_bancaire(
            "Caisse Epargne", "Livret A", "FR1420041010050500013M02606", ["51210"]
        )
        self.assertTrue(ok2, msg2)

        self.assertIsNone(obtenir_compte_principal())

        # Définition du compte 1 comme principal
        ok_p1, _ = definir_compte_principal(id1)
        self.assertTrue(ok_p1)
        self.assertEqual(obtenir_compte_principal()["id_compte_banque"], id1)

        # Bascule sur le compte 2 -> le compte 1 n'est plus principal
        ok_p2, _ = definir_compte_principal(id2)
        self.assertTrue(ok_p2)
        self.assertEqual(obtenir_compte_principal()["id_compte_banque"], id2)
        tous = lister_comptes_bancaires()
        self.assertEqual(tous[0]["id_compte_banque"], id2)  # Principal trié en premier
        self.assertEqual(sum(1 for c in tous if c["est_principal"] == 1), 1)

        # Désactiver le compte principal lui retire le statut principal
        ok_maj, _, _ = creer_ou_maj_compte_bancaire(
            "Caisse Epargne",
            "Livret A",
            "FR1420041010050500013M02606",
            ["51210"],
            id_compte_banque=id2,
            actif=0,
        )
        self.assertTrue(ok_maj)
        self.assertIsNone(obtenir_compte_principal())

        # Impossible de marquer un compte inactif comme principal
        ok_refus, _ = definir_compte_principal(id2)
        self.assertFalse(ok_refus)

    def test_chargement_config_tableau_bord_xml(self):
        """Vérifie le chargement du fichier config/tableau_bord.xml et la validation stricte."""
        cfg = tdb_data.charger_config_tableau_bord_xml()
        self.assertEqual(cfg["seuil_alerte_defaut"], Decimal("85.00"))
        self.assertGreaterEqual(len(cfg["budgets"]), 1)
        self.assertIsNotNone(cfg["controles"])

        # XML invalide -> ValueError
        bad_xml = os.path.join(self.temp_dir, "bad_tdb.xml")
        with open(bad_xml, "w", encoding="utf-8") as f:
            f.write("<tableau_bord><budgets_surveilles><poste compte='ABC'/></budgets_surveilles></tableau_bord>")
        with self.assertRaises(ValueError):
            tdb_data.charger_config_tableau_bord_xml(bad_xml)

    def test_soldes_bancaires_et_tresorerie_du_pire(self):
        """Vérifie les soldes bancaires et le calcul exact de la trésorerie du pire fin de mois."""
        self.inserer_compte_test("51200", "BNP Courant")
        self.inserer_compte_test("51210", "Livret A")
        self.inserer_compte_test("40110", "Fournisseur EDF")
        self.inserer_compte_test("41110", "Client Remboursement")
        self.inserer_compte_test("60610", "Alimentation")
        self.inserer_compte_test("61300", "Loyer")
        self.inserer_compte_test("70100", "Salaires")

        _, _, id_princ = creer_ou_maj_compte_bancaire(
            "BNP", "Courant", "FR7630006000011234567890189", ["51200"]
        )
        _, _, _ = creer_ou_maj_compte_bancaire(
            "Caisse Epargne", "Livret A", "FR1420041010050500013M02606", ["51210"]
        )
        definir_compte_principal(id_princ)
        synchroniser_tiers_depuis_plan(2026)

        # Solde 51200 = +2000.00 €, Solde 51210 = +5000.00 €
        self._inserer_piece(2026, 1, "01/11/2026", "Salaire", [("51200", 2000.0, 0.0), ("70100", 0.0, 2000.0)])
        self._inserer_piece(2026, 2, "01/11/2026", "Epargne", [("51210", 5000.0, 0.0), ("70100", 0.0, 5000.0)])

        # Dette tiers 1 : 300 € échue le 28/11/2026 -> INCLUSE dans la trésorerie du pire de novembre
        mvts_d1 = self._inserer_piece(2026, 3, "05/11/2026", "Facture EDF", [("60610", 300.0, 0.0), ("40110", 0.0, 300.0)])
        definir_echeance_mouvement(mvts_d1[1], "28/11/2026")

        # Dette tiers 2 : 150 € échue le 15/12/2026 -> EXCLUE (mois suivant)
        mvts_d2 = self._inserer_piece(2026, 4, "10/11/2026", "Facture Dec", [("60610", 150.0, 0.0), ("40110", 0.0, 150.0)])
        definir_echeance_mouvement(mvts_d2[1], "15/12/2026")

        # Créance client : 400 € échue le 20/11/2026 -> EXCLUE (scénario du pire)
        mvts_c1 = self._inserer_piece(2026, 5, "05/11/2026", "Créance", [("41110", 400.0, 0.0), ("70100", 0.0, 400.0)])
        definir_echeance_mouvement(mvts_c1[0], "20/11/2026")

        # Abonnement loyer 700 € / mois à partir de novembre 2026 (crédite 51200, statut A_VENIR)
        ok_abo, msg_abo, _ = creer_abonnement(
            libelle="Loyer",
            date_debut="28/11/2026",
            date_fin=None,
            jour_prelevement=28,
            montant=700.0,
            compte_debit="61300",
            compte_credit="51200",
            annee=2026,
        )
        self.assertTrue(ok_abo, msg_abo)

        soldes = tdb_data.calculer_soldes_comptes_bancaires(2026)
        self.assertEqual(soldes["total_compta"], Decimal("7000.00"))
        self.assertEqual(soldes["comptes"][0]["solde_compta"], Decimal("2000.00"))

        pire = tdb_data.calculer_tresorerie_du_pire(2026, date_ref=date(2026, 11, 25))
        self.assertEqual(pire["solde_principal"], Decimal("2000.00"))
        self.assertEqual(pire["dettes_tiers"], Decimal("300.00"))
        self.assertEqual(pire["nb_dettes_tiers"], 1)
        self.assertEqual(pire["abonnements_a_venir"], Decimal("700.00"))
        self.assertEqual(pire["nb_abonnements"], 1)
        # 2000 - 300 - 700 = 1000.00 €
        self.assertEqual(pire["tresorerie_pire"], Decimal("1000.00"))

    def test_budgets_surveilles_par_racine_et_compte_imputable(self):
        """Vérifie l'agrégation par racine et par compte 5 chiffres avec libellés issus du plan."""
        self.inserer_compte_test("51200", "Banque")
        self.inserer_compte_test("606", "ALIMENTAIRE")
        self.inserer_compte_test("60610", "Courses supermarché")
        self.inserer_compte_test("60620", "Boulangerie")
        self.inserer_compte_test("64210", "Carburant")

        # Budget Novembre 2026 : 60610 = 400 €, 60620 = 100 € (total racine 606 = 500 €), 64210 = 100 €
        definir_montant_budget(2026, 11, "charges_decaissables", "60610", 400.0)
        definir_montant_budget(2026, 11, "charges_decaissables", "60620", 100.0)
        definir_montant_budget(2026, 11, "charges_decaissables", "64210", 100.0)

        # Réalisé Novembre 2026 : 60610 = 360 €, 60620 = 90 € (450/500 = 90% -> ALERTE), 64210 = 120 € (DEPASSE)
        self._inserer_piece(
            2026,
            1,
            "10/11/2026",
            "Courses",
            [("60610", 360.0, 0.0), ("60620", 90.0, 0.0), ("51200", 0.0, 450.0)],
        )
        self._inserer_piece(
            2026,
            2,
            "12/11/2026",
            "Essence",
            [("64210", 120.0, 0.0), ("51200", 0.0, 120.0)],
        )

        postes_cfg = [
            {"compte": "606", "seuil_alerte_pct": Decimal("85"), "actif": True},
            {"compte": "606", "exclure": ["60620"], "libelle": "Courses hors boulangerie", "seuil_alerte_pct": Decimal("85"), "actif": True},
            {"compte": "64210", "libelle": "Carburant voiture", "seuil_alerte_pct": Decimal("85"), "actif": True},
            {"compte": "606,64210", "libelle": "Courses + Carburant", "seuil_alerte_pct": Decimal("85"), "actif": True},
        ]
        res = tdb_data.calculer_budgets_surveilles_mois(
            annee=2026, mois=11, config_budgets=postes_cfg
        )
        self.assertEqual(len(res), 4)

        r_606 = res[0]
        self.assertEqual(r_606["libelle"], "ALIMENTAIRE")  # Fallback plan de comptes
        self.assertEqual(r_606["prevu"], Decimal("500.00"))
        self.assertEqual(r_606["realise"], Decimal("450.00"))
        self.assertEqual(r_606["reste"], Decimal("50.00"))
        self.assertEqual(r_606["statut"], "ALERTE")

        r_606_ex = res[1]
        self.assertEqual(r_606_ex["libelle"], "Courses hors boulangerie")
        self.assertEqual(r_606_ex["prevu"], Decimal("400.00"))
        self.assertEqual(r_606_ex["realise"], Decimal("360.00"))
        self.assertEqual(r_606_ex["reste"], Decimal("40.00"))

        r_642 = res[2]
        self.assertEqual(r_642["libelle"], "Carburant voiture")  # Libellé personnalisé XML
        self.assertEqual(r_642["reste"], Decimal("-20.00"))
        self.assertEqual(r_642["statut"], "DEPASSE")

        r_groupe = res[3]
        self.assertEqual(r_groupe["libelle"], "Courses + Carburant")
        self.assertEqual(r_groupe["prevu"], Decimal("600.00"))
        self.assertEqual(r_groupe["realise"], Decimal("570.00"))
        self.assertEqual(r_groupe["reste"], Decimal("30.00"))
        self.assertEqual(r_groupe["statut"], "ALERTE")

    def test_controles_comptables_extensibles_et_anomalies(self):
        """Vérifie tous les contrôles d'anomalies et l'extensibilité du registre."""
        self.inserer_compte_test("51200", "Banque", sens_naturel="D")
        self.inserer_compte_test("60610", "Achats", sens_naturel="D")
        self.inserer_compte_test("40110", "Fournisseur Test", sens_naturel="C")
        self.inserer_compte_test("47100", "Compte d'attente", sens_naturel="D")
        synchroniser_tiers_depuis_plan(2026)

        # 1. Compte 60610 créditeur (à l'envers) + 47100 non soldé
        self._inserer_piece(
            2026, 1, "05/11/2026", "Anomalie 1", [("47100", 50.0, 0.0), ("60610", 0.0, 50.0)]
        )
        # 2. Dette échue le 10/11/2026 (date_ref = 25/11/2026)
        mvts_d = self._inserer_piece(
            2026, 2, "01/11/2026", "Dette échue", [("51200", 80.0, 0.0), ("40110", 0.0, 80.0)]
        )
        definir_echeance_mouvement(mvts_d[1], "10/11/2026")
        # 3. Pièce déséquilibrée
        self._inserer_piece(2026, 3, "12/11/2026", "Déséquilibre", [("51200", 10.0, 0.0)])
        # 4. Abonnement en retard (prévu le 05/11/2026, encore A_VENIR)
        creer_abonnement(
            libelle="Internet",
            date_debut="05/11/2026",
            date_fin=None,
            jour_prelevement=5,
            montant=40.0,
            compte_debit="60610",
            compte_credit="51200",
            annee=2026,
        )

        alertes = controles_data.executer_controles_comptables(
            annee=2026, date_ref=date(2026, 11, 25)
        )
        ids_detectes = {a["controle_id"] for a in alertes}
        self.assertTrue(
            {
                "comptes_a_lenvers",
                "echeances_tiers_depassees",
                "comptes_attente_471",
                "abonnements_en_retard",
                "pieces_desequilibrees",
            }.issubset(ids_detectes)
        )

        # Extensibilité : ajout d'un contrôle personnalisé via le décorateur
        try:
            @controles_data.enregistrer_controle("test_custom", "Contrôle de test")
            def _ctrl_custom(annee, dt_ref, params):
                return [
                    {
                        "controle_id": "test_custom",
                        "severite": "INFO",
                        "titre": "Custom",
                        "detail": f"Param={params.get('val', '')}",
                        "compte": "",
                    }
                ]

            res_custom = controles_data.executer_controles_comptables(
                annee=2026,
                date_ref=date(2026, 11, 25),
                config_controles=[{"id": "test_custom", "actif": True, "params": {"val": "OK"}}],
            )
            self.assertEqual(len(res_custom), 1)
            self.assertEqual(res_custom[0]["detail"], "Param=OK")
        finally:
            controles_data.REGISTRE_CONTROLES.pop("test_custom", None)

    def test_notes_tableau_bord_crud(self):
        """Vérifie l'ajout, la modification, la suppression et le refus des notes vides."""
        ok_vide, _, _ = tdb_data.ajouter_note_tableau_bord("   ")
        self.assertFalse(ok_vide)

        ok_add, _, id_n = tdb_data.ajouter_note_tableau_bord("Vérifier facture eau")
        self.assertTrue(ok_add)
        self.assertIsNotNone(id_n)

        notes = tdb_data.lister_notes_tableau_bord()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["contenu"], "Vérifier facture eau")

        ok_maj, _ = tdb_data.modifier_note_tableau_bord(id_n, "Facture eau vérifiée")
        self.assertTrue(ok_maj)
        self.assertEqual(tdb_data.lister_notes_tableau_bord()[0]["contenu"], "Facture eau vérifiée")

        ok_del, _ = tdb_data.supprimer_note_tableau_bord(id_n)
        self.assertTrue(ok_del)
        self.assertEqual(tdb_data.lister_notes_tableau_bord(), [])

    def test_caisse_creation_et_rapprochement_perte_gain_et_conforme(self):
        """Vérifie la création d'une caisse (sans IBAN) et son rapprochement (67140 perte / 77140 gain)."""
        self.inserer_compte_test("53010", "Porte-monnaie", sens_naturel="D")
        self.inserer_compte_test("51200", "Banque", sens_naturel="D")
        self.inserer_compte_test("67140", "Perte sur écart de caisse", sens_naturel="D")
        self.inserer_compte_test("77140", "Gain sur écart de caisse", sens_naturel="C")

        # 1. Création d'une caisse liquide sans IBAN
        ok_c, msg_c, id_caisse = creer_ou_maj_compte_bancaire(
            nom_banque="Caisse",
            libelle="Porte-monnaie espèces",
            iban="",
            comptes_lies=["53010"],
            type_compte="CAISSE",
        )
        self.assertTrue(ok_c, msg_c)
        fiche = obtenir_compte_bancaire(id_caisse)
        self.assertEqual(fiche["type_compte"], "CAISSE")
        self.assertTrue(fiche["iban"].startswith("CAISSE-"))

        # Alimentation de la caisse : +100.00 € (retrait DAB)
        self._inserer_piece(
            2026, 1, "02/11/2026", "Retrait DAB", [("53010", 100.0, 0.0), ("51200", 0.0, 100.0)]
        )
        self.assertEqual(calculer_solde_attendu_caisse(id_caisse, 2026), Decimal("100.00"))

        # 2. Refus si écart sans justification
        ok_sans_j, _, _ = valider_rapprochement_caisse(
            id_caisse, montant_reel=92.50, justification="", date_controle="10/11/2026", annee=2026
        )
        self.assertFalse(ok_sans_j)

        # 3. Perte de caisse (-7.50 €) -> Débit 67140 / Crédit 53010
        ok_p, msg_p, info_p = valider_rapprochement_caisse(
            id_caisse,
            montant_reel=92.50,
            justification="Ticket boulangerie perdu",
            date_controle="10/11/2026",
            annee=2026,
        )
        self.assertTrue(ok_p, msg_p)
        self.assertEqual(info_p["ecart"], Decimal("-7.50"))
        self.assertEqual(info_p["compte_ecart"], COMPTE_PERTE_ECART_CAISSE)
        self.assertEqual(calculer_solde_attendu_caisse(id_caisse, 2026), Decimal("92.50"))

        with bdd.connexion_bdd() as conn:
            mvts = conn.execute(
                "SELECT id_compte, debit, credit FROM mouvements WHERE id_op = ? ORDER BY id_mouvement;",
                (info_p["id_op"],),
            ).fetchall()
        self.assertEqual([(m["id_compte"], m["debit"], m["credit"]) for m in mvts], [
            ("67140", 7.50, 0.0),
            ("53010", 0.0, 7.50),
        ])

        # 4. Gain de caisse (+2.50 € : réel 95.00 € vs attendu 92.50 €) -> Débit 53010 / Crédit 77140
        ok_g, msg_g, info_g = valider_rapprochement_caisse(
            id_caisse,
            montant_reel=95.00,
            justification="Monnaie retrouvée dans veste",
            date_controle="15/11/2026",
            annee=2026,
        )
        self.assertTrue(ok_g, msg_g)
        self.assertEqual(info_g["ecart"], Decimal("2.50"))
        self.assertEqual(info_g["compte_ecart"], COMPTE_GAIN_ECART_CAISSE)
        self.assertEqual(calculer_solde_attendu_caisse(id_caisse, 2026), Decimal("95.00"))

        with bdd.connexion_bdd() as conn:
            mvts_g = conn.execute(
                "SELECT id_compte, debit, credit FROM mouvements WHERE id_op = ? ORDER BY id_mouvement;",
                (info_g["id_op"],),
            ).fetchall()
        self.assertEqual([(m["id_compte"], m["debit"], m["credit"]) for m in mvts_g], [
            ("53010", 2.50, 0.0),
            ("77140", 0.0, 2.50),
        ])

        # 5. Caisse conforme (95.00 €) -> aucune écriture générée
        ok_eq, msg_eq, info_eq = valider_rapprochement_caisse(
            id_caisse, montant_reel=95.00, justification="", date_controle="20/11/2026", annee=2026
        )
        self.assertTrue(ok_eq, msg_eq)
        self.assertIsNone(info_eq["id_op"])
        self.assertEqual(info_eq["ecart"], Decimal("0.00"))

        # Historique : 3 comptages enregistrés
        hist = lister_historique_rapprochements_caisse(id_caisse, 2026)
        self.assertEqual(len(hist), 3)

        # Vérification présence de 67140 et 77140 dans config/plan_comptes_defaut.csv
        with open(bdd.DEFAULT_PLAN_COMPTES_CSV, "r", encoding="utf-8") as f:
            contenu_csv = f.read()
        self.assertIn("67140;;Perte sur écart de caisse;671;6;D", contenu_csv)
        self.assertIn("77140;;Gain sur écart de caisse;771;7;C", contenu_csv)

    def test_budgets_cumul_debut_annee_et_simulation_date_systeme(self):
        """Vérifie le cumul 01/01 -> fin du mois libéré et la date système simulée de session."""
        self.inserer_compte_test("51200", "Banque")
        self.inserer_compte_test("606", "ALIMENTAIRE")
        self.inserer_compte_test("60610", "Courses")

        # Budgets mensuels : Jan=200 €, Fév=200 €, Mars=200 € (Mars ne doit PAS être libéré en Février)
        definir_montant_budget(2026, 1, "charges_decaissables", "60610", 200.0)
        definir_montant_budget(2026, 2, "charges_decaissables", "60610", 200.0)
        definir_montant_budget(2026, 3, "charges_decaissables", "60610", 200.0)

        # Dépenses : Jan=150 €, Fév=100 € -> cumul au 28/02 : prévu=400 €, réalisé=250 €, reste=+150 €
        self._inserer_piece(2026, 1, "15/01/2026", "Courses Jan", [("60610", 150.0, 0.0), ("51200", 0.0, 150.0)])
        self._inserer_piece(2026, 2, "10/02/2026", "Courses Fev", [("60610", 100.0, 0.0), ("51200", 0.0, 100.0)])

        try:
            session.definir_date_simulee(date(2026, 2, 15))
            self.assertTrue(session.est_date_simulee())
            self.assertEqual(session.obtenir_date_du_jour(), date(2026, 2, 15))

            res = tdb_data.calculer_budgets_surveilles_mois(
                annee=2026,
                config_budgets=[{"compte": "606", "libelle": "Courses", "seuil_alerte_pct": Decimal("85"), "actif": True}],
            )
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0]["prevu"], Decimal("400.00"))
            self.assertEqual(res[0]["realise"], Decimal("250.00"))
            self.assertEqual(res[0]["reste"], Decimal("150.00"))

            tdb = tdb_data.calculer_tableau_bord_complet(annee=2026)
            self.assertEqual(tdb["mois"], 2)
            self.assertEqual(tdb["nom_mois"], "Février")
            self.assertEqual(tdb["tresorerie_pire"]["fin_mois"], "28/02/2026")
        finally:
            session.definir_date_simulee(None)
            self.assertFalse(session.est_date_simulee())

    def test_horizon_budgets_restants_mois_trimestre_annuel(self):
        """Vérifie le basculement d'horizon MOIS / TRIMESTRE / ANNUEL du bloc Budgets restants."""
        self.inserer_compte_test("60610", "Courses", sens_naturel="D")
        for m in range(1, 13):
            definir_montant_budget(2026, m, "charges_decaissables", "60610", 100.0)

        # En Février 2026 : MOIS -> fin 28/02 (200 €), TRIMESTRE -> fin 31/03 (300 €), ANNUEL -> fin 31/12 (1200 €)
        d_mois = tdb_data.calculer_tableau_bord_complet(
            annee=2026, date_ref=date(2026, 2, 10), horizon_budget="MOIS"
        )
        d_trim = tdb_data.calculer_tableau_bord_complet(
            annee=2026, date_ref=date(2026, 2, 10), horizon_budget="TRIMESTRE"
        )
        d_an = tdb_data.calculer_tableau_bord_complet(
            annee=2026, date_ref=date(2026, 2, 10), horizon_budget="ANNUEL"
        )
        self.assertEqual(d_mois["fin_budget"], "28/02/2026")
        self.assertEqual(d_trim["fin_budget"], "31/03/2026")
        self.assertEqual(d_an["fin_budget"], "31/12/2026")
        self.assertEqual(d_mois["mois_fin_budget"], 2)
        self.assertEqual(d_trim["mois_fin_budget"], 3)
        self.assertEqual(d_an["mois_fin_budget"], 12)

    def test_controles_qualite_comptable_avances_et_contrat_xml(self):
        """Vérifie les 12 nouveaux contrôles de qualité comptable et le contrat XML <-> REGISTRE_CONTROLES."""
        from modules.banque.banques_data import creer_ligne_releve_manuelle

        # Contrat XML : tous les contrôles déclarés dans config/tableau_bord.xml existent dans REGISTRE_CONTROLES
        cfg = tdb_data.charger_config_tableau_bord_xml()
        ids_xml = {c["id"] for c in cfg["controles"]}
        self.assertEqual(ids_xml, set(controles_data.REGISTRE_CONTROLES.keys()))
        self.assertEqual(len(ids_xml), 27)

        self.inserer_compte_test("51200", "Banque", sens_naturel="D")
        self.inserer_compte_test("58000", "Virements internes", sens_naturel="D")
        self.inserer_compte_test("60610", "Achats", sens_naturel="D")
        self.inserer_compte_test("40110", "Fournisseur A", sens_naturel="C")
        self.inserer_compte_test("12000", "Résultat bénéfice", sens_naturel="C")
        self.inserer_compte_test("21830", "Matériel informatique", sens_naturel="D")
        self.inserer_compte_test("10100", "Capital", sens_naturel="C")
        synchroniser_tiers_depuis_plan(2026)

        _, _, id_cb = creer_ou_maj_compte_bancaire(
            "BNP", "Courant", "FR7630006000011234567890189", ["51200"]
        )

        # 1. Virement interne 58000 non soldé + suspens bancaire ancien (> 45j) + absence de concordance
        self._inserer_piece(
            2026, 1, "01/09/2026", "Transfert interne", [("58000", 200.0, 0.0), ("51200", 0.0, 200.0)]
        )
        # 2 & 3. Doublon potentiel au Journal (pièces #2 et #3 identiques à 1 jour d'écart)
        self._inserer_piece(
            2026, 2, "10/11/2026", "Facture double", [("60610", 42.0, 0.0), ("51200", 0.0, 42.0)]
        )
        self._inserer_piece(
            2026, 3, "11/11/2026", "Facture double", [("60610", 42.0, 0.0), ("51200", 0.0, 42.0)]
        )
        # 4. Résultat N-1 non affecté (12000 non soldé) + Immo 21830 sans fiche
        self._inserer_piece(
            2026, 4, "01/01/2026", "AN", [("21830", 1000.0, 0.0), ("12000", 0.0, 1000.0)]
        )
        # 5 & 6. Tiers 40110 soldé à 0,00 € mais non lettré (et sans date d'échéance)
        self._inserer_piece(
            2026, 5, "05/11/2026", "Facture F", [("60610", 60.0, 0.0), ("40110", 0.0, 60.0)]
        )
        self._inserer_piece(
            2026, 6, "06/11/2026", "Règlement F", [("40110", 60.0, 0.0), ("51200", 0.0, 60.0)]
        )
        # 7. Rupture num_piece (saut de #6 à #8) + date hors exercice + compte inconnu + pièce déséquilibrée
        self._inserer_piece(
            2026, 8, "15/11/2025", "Hors exercice", [("99999", 10.0, 0.0)]
        )
        # 8. Ligne OFX non rapprochée ancienne (> 30j)
        with bdd.connexion_bdd() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO releves_imports (id_compte_banque, nom_fichier, date_import)
                VALUES (?, 'test.ofx', '02/10/2026 10:00:00');
                """,
                (id_cb,),
            )
            id_imp = cur.lastrowid
            conn.commit()
        ok_rl, msg_rl, _ = creer_ligne_releve_manuelle(
            id_imp, "01/10/2026", -25.0, "CB ancienne non pointée"
        )
        self.assertTrue(ok_rl, msg_rl)

        alertes = controles_data.executer_controles_comptables(
            annee=2026, date_ref=date(2026, 11, 25), config_controles=cfg["controles"]
        )
        ids_detectes = {a["controle_id"] for a in alertes}

        attendus = {
            "virements_internes_580",
            "suspens_bancaires_anciens",
            "releves_ofx_en_attente",
            "doublons_potentiels_journal",
            "resultat_non_affecte",
            "integrite_imputations",
            "tiers_a_lettrer",
            "tiers_sans_echeance",
            "concordance_banque_obsolete",
            "immobilisations_coherence",
            "rupture_sequence_pieces",
            "pieces_desequilibrees",
        }
        self.assertTrue(
            attendus.issubset(ids_detectes),
            f"Contrôles manquants : {attendus - ids_detectes}",
        )

    def test_edition_ajout_suppression_agregats_xml(self):
        """Vérifie l'ajout, la modification et la suppression d'agrégats XML en préservant commentaires et contrôles."""
        import shutil

        xml_tmp = os.path.join(self.temp_dir, "tableau_bord_copy.xml")
        shutil.copyfile(tdb_data.CONFIG_TABLEAU_BORD_PATH, xml_tmp)

        cfg_avant = tdb_data.charger_config_tableau_bord_xml(xml_tmp)
        nb_init = len(cfg_avant["budgets"])
        nb_ctrl_init = len(cfg_avant["controles"])

        # 1. Ajout d'un nouvel agrégat avec inclusions (+), exclusions (-) et caractère '&'
        ok_add, msg_add = tdb_data.ajouter_ou_maj_poste_budget_xml(
            libelle="Maison & Jardin",
            codes_inclus=["605", "61500"],
            codes_exclus=["60590"],
            seuil_alerte_pct="80",
            chemin_xml=xml_tmp,
        )
        self.assertTrue(ok_add, msg_add)

        cfg_apres_add = tdb_data.charger_config_tableau_bord_xml(xml_tmp)
        self.assertEqual(len(cfg_apres_add["budgets"]), nb_init + 1)
        dernier = cfg_apres_add["budgets"][-1]
        self.assertEqual(dernier["libelle"], "Maison & Jardin")
        self.assertEqual(dernier["codes"], ["605", "61500"])
        self.assertEqual(dernier["exclure"], ["60590"])
        self.assertEqual(dernier["seuil_alerte_pct"], Decimal("80.00"))

        # 2. Modification de l'agrégat ajouté
        ok_maj, msg_maj = tdb_data.ajouter_ou_maj_poste_budget_xml(
            libelle="Maison seul",
            codes_inclus=["605"],
            codes_exclus=[],
            index_existant=nb_init,
            seuil_alerte_pct="85",
            chemin_xml=xml_tmp,
        )
        self.assertTrue(ok_maj, msg_maj)
        cfg_apres_maj = tdb_data.charger_config_tableau_bord_xml(xml_tmp)
        self.assertEqual(cfg_apres_maj["budgets"][nb_init]["libelle"], "Maison seul")
        self.assertEqual(cfg_apres_maj["budgets"][nb_init]["exclure"], [])

        # 3. Suppression de l'agrégat ajouté
        ok_del, msg_del = tdb_data.supprimer_poste_budget_xml(nb_init, chemin_xml=xml_tmp)
        self.assertTrue(ok_del, msg_del)
        cfg_final = tdb_data.charger_config_tableau_bord_xml(xml_tmp)
        self.assertEqual(len(cfg_final["budgets"]), nb_init)
        self.assertEqual(len(cfg_final["controles"]), nb_ctrl_init)

        # Vérification que l'en-tête documentaire commenté est intact
        with open(xml_tmp, "r", encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("GUIDE DE PERSONNALISATION DES BALISES XML", txt)

    def test_suivi_soldes_evolution_et_couleurs_notes(self):
        """Vérifie les niveaux de couleur des notes et le suivi d'évolution des soldes (<soldes_suivis>)."""
        import shutil

        # 1. Notes avec niveaux NORMAL / ALERTE / CRITIQUE
        ok_n, _, id_n = tdb_data.ajouter_note_tableau_bord("Vérifier assurance", niveau="ALERTE")
        self.assertTrue(ok_n)
        self.assertEqual(tdb_data.lister_notes_tableau_bord()[0]["niveau"], "ALERTE")

        ok_b1, _, niv1 = tdb_data.basculer_niveau_note_tableau_bord(id_n)
        self.assertTrue(ok_b1)
        self.assertEqual(niv1, "CRITIQUE")
        ok_b2, _, niv2 = tdb_data.basculer_niveau_note_tableau_bord(id_n)
        self.assertTrue(ok_b2)
        self.assertEqual(niv2, "NORMAL")

        # 2. Suivi de soldes : Epargne de précaution 27110 (avec AN) + Livret sans AN
        self.inserer_compte_test("27110", "Epargne de précaution", sens_naturel="D")
        self.inserer_compte_test("27120", "Autre épargne", sens_naturel="D")
        self.inserer_compte_test("51200", "Banque", sens_naturel="D")
        self.inserer_compte_test("10100", "Capital", sens_naturel="C")

        # Ouverture [AN] sur 27110 = 1000.00 €
        with bdd.connexion_bdd() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO operations (annee, num_piece, date_op, libelle, type_op) VALUES (2026, 1, '01/01/2026', 'AN', 'OUVERTURE');"
            )
            id_an = cur.lastrowid
            cur.execute("INSERT INTO mouvements (id_op, id_compte, debit, credit) VALUES (?, '27110', 1000.0, 0.0);", (id_an,))
            cur.execute("INSERT INTO mouvements (id_op, id_compte, debit, credit) VALUES (?, '10100', 0.0, 1000.0);", (id_an,))
            conn.commit()

        # Versement courant +250.00 € sur 27110 (+25%), et +300.00 € sur 27120 (ouverture = 0)
        self._inserer_piece(2026, 2, "10/02/2026", "Virement épargne", [("27110", 250.0, 0.0), ("51200", 0.0, 250.0)])
        self._inserer_piece(2026, 3, "15/02/2026", "Virement livret", [("27120", 300.0, 0.0), ("51200", 0.0, 300.0)])

        suivis = tdb_data.calculer_soldes_suivis(
            annee=2026,
            config_soldes=[
                {"compte": "27110", "libelle": "Epargne de précaution", "actif": True},
                {"compte": "27120", "libelle": "Autre épargne", "actif": True},
            ],
        )
        self.assertEqual(len(suivis), 2)
        self.assertEqual(suivis[0]["solde_ouverture"], Decimal("1000.00"))
        self.assertEqual(suivis[0]["solde_actuel"], Decimal("1250.00"))
        self.assertEqual(suivis[0]["variation"], Decimal("250.00"))
        self.assertEqual(suivis[0]["variation_pct"], Decimal("25.00"))

        self.assertEqual(suivis[1]["solde_ouverture"], Decimal("0.00"))
        self.assertEqual(suivis[1]["solde_actuel"], Decimal("300.00"))
        self.assertEqual(suivis[1]["variation"], Decimal("300.00"))
        self.assertIsNone(suivis[1]["variation_pct"])

        # 3. Persistance XML <soldes_suivis>
        xml_tmp = os.path.join(self.temp_dir, "tdb_soldes.xml")
        shutil.copyfile(tdb_data.CONFIG_TABLEAU_BORD_PATH, xml_tmp)
        cfg0 = tdb_data.charger_config_tableau_bord_xml(xml_tmp)
        self.assertEqual(cfg0["soldes_suivis"][0]["compte"], "27110")

        ok_s, msg_s = tdb_data.ajouter_ou_maj_solde_suivi_xml(
            libelle="Epargne totale", codes_inclus=["271"], codes_exclus=["27190"], chemin_xml=xml_tmp
        )
        self.assertTrue(ok_s, msg_s)
        cfg1 = tdb_data.charger_config_tableau_bord_xml(xml_tmp)
        self.assertEqual(len(cfg1["soldes_suivis"]), len(cfg0["soldes_suivis"]) + 1)

        ok_d, msg_d = tdb_data.supprimer_solde_suivi_xml(len(cfg0["soldes_suivis"]), chemin_xml=xml_tmp)
        self.assertTrue(ok_d, msg_d)
        self.assertEqual(len(tdb_data.charger_config_tableau_bord_xml(xml_tmp)["soldes_suivis"]), len(cfg0["soldes_suivis"]))

    def test_rupture_sequence_pieces_ignore_suppressions_auditees(self):
        """Vérifie qu'une suppression tracée en audit ne lève pas 'rupture_sequence_pieces', contrairement à un trou non tracé."""
        from modules.analyse.controles_compta_data import controle_rupture_sequence_pieces
        from modules.comptabilite.journal_data import supprimer_operation_et_mouvements

        self.inserer_compte_test("51210", "Banque", sens_naturel="D")
        self.inserer_compte_test("60700", "Achats", sens_naturel="D")

        self.inserer_operation_test(
            "01/01/2026", "Pièce 1", [("60700", 10.0, 0.0), ("51210", 0.0, 10.0)], num_piece=1
        )
        id_op2 = self.inserer_operation_test(
            "02/01/2026", "Pièce 2", [("60700", 20.0, 0.0), ("51210", 0.0, 20.0)], num_piece=2
        )
        id_op3 = self.inserer_operation_test(
            "03/01/2026", "Pièce 3", [("60700", 30.0, 0.0), ("51210", 0.0, 30.0)], num_piece=3
        )
        self.inserer_operation_test(
            "04/01/2026", "Pièce 4", [("60700", 40.0, 0.0), ("51210", 0.0, 40.0)], num_piece=4
        )

        # 1. Suppression volontaire via le logiciel (pièce #2) -> tracée en audit -> aucune alerte
        ok, msg = supprimer_operation_et_mouvements(id_op2)
        self.assertTrue(ok, msg)
        alertes = controle_rupture_sequence_pieces(2026, date(2026, 1, 10), {})
        self.assertEqual(alertes, [])

        # 2. Suppression sauvage SQL hors audit (pièce #3) -> alerte uniquement sur #3 (pas #2)
        conn = bdd.get_connection()
        conn.execute("DELETE FROM mouvements WHERE id_op = ?;", (id_op3,))
        conn.execute("DELETE FROM operations WHERE id_op = ?;", (id_op3,))
        conn.commit()
        conn.close()

        alertes2 = controle_rupture_sequence_pieces(2026, date(2026, 1, 10), {})
        self.assertEqual(len(alertes2), 1)
        self.assertIn("#3", alertes2[0]["detail"])
        self.assertNotIn("#2", alertes2[0]["detail"])

    def test_controle_derives_budget_imputation(self):
        """Vérifie la revue analytique Réalisé vs Budget (seuils %/€ et hors budget)."""
        from modules.analyse.controles_compta_data import (
            controle_derives_budget_imputation,
        )

        self.inserer_compte_test("51210", "Banque", sens_naturel="D")
        self.inserer_compte_test("64220", "Réparations voiture", sens_naturel="D")
        self.inserer_compte_test("64321", "Restaurant", sens_naturel="D")
        self.inserer_compte_test("60501", "Petit matériel", sens_naturel="D")

        # 1. Sans aucun budget saisi -> aucune alerte même avec de grosses dépenses
        self.inserer_operation_test(
            "10/01/2026",
            "Grosse dépense",
            [("64220", 300.0, 0.0), ("51210", 0.0, 300.0)],
            num_piece=1,
        )
        self.assertEqual(
            controle_derives_budget_imputation(2026, date(2026, 1, 20), {}), []
        )

        # 2. Ajout d'un budget mensuel sur janvier : 64220 = 80 €, 64321 = 10 € (60501 non budgété)
        conn = bdd.get_connection()
        conn.execute(
            "INSERT INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant) VALUES (2026, 1, 'charges_decaissables', '64220', 80.0);"
        )
        conn.execute(
            "INSERT INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant) VALUES (2026, 1, 'charges_decaissables', '64321', 10.0);"
        )
        conn.commit()
        conn.close()

        # Petit écart sur 64321 (30 € vs 10 € = +200 % mais seulement +20 € < 100 €) -> ignoré
        self.inserer_operation_test(
            "12/01/2026",
            "Petit resto",
            [("64321", 30.0, 0.0), ("51210", 0.0, 30.0)],
            num_piece=2,
        )
        # Grosse dépense hors budget sur 60501 (400 € >= 150 €) -> signalé
        self.inserer_operation_test(
            "15/01/2026",
            "Achat matériel hors budget",
            [("60501", 400.0, 0.0), ("51210", 0.0, 400.0)],
            num_piece=3,
        )

        alertes = controle_derives_budget_imputation(
            2026,
            date(2026, 1, 20),
            {"seuil_pct": "100", "seuil_euros": "100", "seuil_hors_budget": "150"},
        )
        comptes_alertes = [a["compte"] for a in alertes]
        self.assertEqual(comptes_alertes, ["60501", "64220"])
        self.assertNotIn("64321", comptes_alertes)
        self.assertTrue(all(a["severite"] == "INFO" for a in alertes))

    def test_controle_budget_vs_abonnements(self):
        """Vérifie le contrôle asymétrique Budget annuel effectif vs Échéances d'abonnements."""
        from modules.analyse.budget_data import creer_transfert_budget
        from modules.analyse.controles_compta_data import controle_budget_vs_abonnements
        from modules.comptabilite.abonnements_data import creer_abonnement

        self.inserer_compte_test("51210", "Banque")
        self.inserer_compte_test("60610", "Énergie")
        self.inserer_compte_test("61600", "Assurance")

        # 1. Deux abonnements actifs sur 2026 : 12 * 100 € = 1200 € sur 60610 ; 12 * 50 € = 600 € sur 61600
        ok1, msg1, _ = creer_abonnement(
            "EDF", "01/01/2026", "31/12/2026", 5, 100.0, "60610", "51210", annee=2026
        )
        self.assertTrue(ok1, msg1)
        ok2, msg2, _ = creer_abonnement(
            "Assurance", "01/01/2026", "31/12/2026", 5, 50.0, "61600", "51210", annee=2026
        )
        self.assertTrue(ok2, msg2)

        # Avec la couche dynamique d'échéanciers, le budget couvre nativement 100 % des abonnements -> 0 alerte
        self.assertEqual(
            controle_budget_vs_abonnements(2026, date(2026, 2, 1), {"tolerance_euros": "5"}),
            [],
        )

        # Si un transfert sortant réduit le budget effectif de 61600 de 200 € (600 -> 400 < 600) -> ALERTE -200 €
        ok_t, msg_t = creer_transfert_budget(
            2026, 1, "charges_decaissables", "61600", 1, "charges_decaissables", "60610", 200.0
        )
        self.assertTrue(ok_t, msg_t)

        alertes = controle_budget_vs_abonnements(
            2026, date(2026, 2, 1), {"tolerance_euros": "5"}
        )
        self.assertEqual(len(alertes), 1)
        self.assertEqual(alertes[0]["compte"], "61600")
        self.assertEqual(alertes[0]["severite"], "ALERTE")
        self.assertIn("200.00", alertes[0]["detail"])

    def test_controle_alignement_budget_tresorerie(self):
        """Vérifie le contrôle d'alignement Budget <-> Échéanciers <-> Trésorerie réelle."""
        from modules.analyse.controles_compta_data import (
            controle_alignement_budget_tresorerie,
        )
        from modules.comptabilite.abonnements_data import creer_abonnement

        self.inserer_compte_test("51210", "Banque")
        self.inserer_compte_test("51710", "Enveloppe Entretien")
        self.inserer_compte_test("60610", "Énergie")
        self.inserer_compte_test("68110", "Dotation amortissements")

        # Abonnement normal + virement interne enveloppe 512 -> 517 : 100 % aligné (0 alerte)
        creer_abonnement("EDF", "01/01/2026", "31/12/2026", 5, 100.0, "60610", "51210", annee=2026)
        creer_abonnement("Enveloppe Voiture", "01/01/2026", "31/12/2026", 5, 80.0, "51710", "51210", annee=2026)
        self.assertEqual(
            controle_alignement_budget_tresorerie(2026, date(2026, 2, 1), {}),
            [],
        )

        # Échéance anormale (compte 68110 exclu du XML contre 51210) -> ALERTE d'alignement
        creer_abonnement("Anomalie 68", "01/01/2026", "31/01/2026", 10, 50.0, "68110", "51210", annee=2026)
        alertes = controle_alignement_budget_tresorerie(2026, date(2026, 2, 1), {})
        self.assertTrue(any(a["severite"] == "ALERTE" and "Anomalie 68" in a["titre"] for a in alertes))

    def test_budgets_restants_deduit_abonnements_a_venir_sans_double_comptage(self):
        """Vérifie que DISPO € = PRÉVU - RÉAL. - À VENIR et reste stable après comptabilisation."""
        from modules.analyse.budget_data import definir_montant_budget
        from modules.analyse.tableau_bord_data import calculer_budgets_surveilles_mois
        from modules.comptabilite.abonnements_data import (
            comptabiliser_echeance,
            creer_abonnement,
            lister_echeances_abonnement,
        )

        self.inserer_compte_test("51210", "Banque")
        self.inserer_compte_test("64310", "Streaming")
        self.inserer_compte_test("64320", "Sorties")

        # Abonnement Loisirs : 36.23 €/mois sur 64310 + Hors ab. : 145.49 € en janvier sur 64320
        ok_a, _, id_abo = creer_abonnement(
            "Streaming", "01/01/2026", "31/12/2026", 15, 36.23, "64310", "51210", annee=2026
        )
        self.assertTrue(ok_a)
        definir_montant_budget(2026, 1, "charges_decaissables", "64320", 145.49)

        cfg = [{"compte": "643", "codes": ["643"], "libelle": "Loisirs", "seuil_alerte_pct": 85, "actif": True}]

        # 1) Avant prélèvement : PRÉVU = 181.72, RÉAL = 0, À VENIR = 36.23, DISPO = 145.49
        res1 = calculer_budgets_surveilles_mois(annee=2026, mois=1, config_budgets=cfg)
        self.assertEqual(len(res1), 1)
        self.assertEqual(res1[0]["prevu"], Decimal("181.72"))
        self.assertEqual(res1[0]["realise"], Decimal("0.00"))
        self.assertEqual(res1[0]["a_venir"], Decimal("36.23"))
        self.assertEqual(res1[0]["reste"], Decimal("145.49"))

        # 2) Après comptabilisation de l'échéance de janvier : RÉAL = 36.23, À VENIR = 0, DISPO = 145.49 (inchangé !)
        echs = lister_echeances_abonnement(id_abo, annee=2026)
        ech_jan = next(e for e in echs if int(e["mois"]) == 1)
        ok_c, msg_c, _ = comptabiliser_echeance(ech_jan["id_echeance"])
        self.assertTrue(ok_c, msg_c)

        res2 = calculer_budgets_surveilles_mois(annee=2026, mois=1, config_budgets=cfg)
        self.assertEqual(res2[0]["realise"], Decimal("36.23"))
        self.assertEqual(res2[0]["a_venir"], Decimal("0.00"))
        self.assertEqual(res2[0]["reste"], Decimal("145.49"))

    def test_doublons_abonnements_distincts_ignores_et_acquittement_alertes(self):
        """Vérifie : 1) 2 abonnements distincts ne lèvent pas de doublon ; 2) acquittement ciblé + réactivation ; 3) refus sur contrôle critique."""
        from modules.analyse.controles_compta_data import (
            acquitter_alerte_controle,
            executer_controles_comptables,
            lister_acquittements_controles,
            reactiver_alerte_controle,
        )
        from modules.comptabilite.abonnements_data import (
            comptabiliser_echeance,
            creer_abonnement,
            lister_echeances_abonnement,
        )

        self.inserer_compte_test("51210", "Banque")
        self.inserer_compte_test("62510", "SNCF")
        self.inserer_compte_test("60641", "Courses")
        self.inserer_compte_test("64210", "Carburant")

        # 1) Créer 2 abonnements distincts de même montant/comptes/date (ex: ALPAF Romain & Lili)
        ok1, msg1, id_ab1 = creer_abonnement(
            "SNCF MEMBRE 1", "01/01/2026", "31/12/2026", 8, 74.80, "62510", "51210", annee=2026
        )
        ok2, msg2, id_ab2 = creer_abonnement(
            "SNCF MEMBRE 2", "01/01/2026", "31/12/2026", 8, 74.80, "62510", "51210", annee=2026
        )
        self.assertTrue(ok1, msg1)
        self.assertTrue(ok2, msg2)
        e1 = next(e for e in lister_echeances_abonnement(id_ab1, annee=2026) if int(e["mois"]) == 1)
        e2 = next(e for e in lister_echeances_abonnement(id_ab2, annee=2026) if int(e["mois"]) == 1)
        self.assertTrue(comptabiliser_echeance(e1["id_echeance"])[0])
        self.assertTrue(comptabiliser_echeance(e2["id_echeance"])[0])

        cfg_dup = [{"id": "doublons_potentiels_journal", "actif": True, "params": {"jours": 1}}]
        alertes_abos = executer_controles_comptables(annee=2026, config_controles=cfg_dup)
        self.assertEqual(alertes_abos, [], "Deux abonnements distincts ne doivent pas lever de doublon.")

        # 2) Deux saisies manuelles identiques le même jour -> doublon bien détecté
        self._inserer_piece(2026, 100, "15/01/2026", "Courses supérette", [("60641", 42.50, 0.0), ("51210", 0.0, 42.50)])
        self._inserer_piece(2026, 101, "15/01/2026", "Courses supérette", [("60641", 42.50, 0.0), ("51210", 0.0, 42.50)])
        alertes_dup = executer_controles_comptables(annee=2026, config_controles=cfg_dup)
        self.assertEqual(len(alertes_dup), 1)
        al = alertes_dup[0]
        self.assertTrue(al["acquittable"])
        self.assertFalse(al["est_acquittee"])

        # 3) Acquitter cette alerte précise -> disparaît des actives, visible en inclure_acquittees=True
        ok_acq, msg_acq = acquitter_alerte_controle(al, motif="Vérifié : deux achats distincts", annee=2026)
        self.assertTrue(ok_acq, msg_acq)
        self.assertEqual(len(lister_acquittements_controles(2026)), 1)
        self.assertEqual(executer_controles_comptables(annee=2026, config_controles=cfg_dup), [])

        toutes = executer_controles_comptables(
            annee=2026, config_controles=cfg_dup, inclure_acquittees=True
        )
        self.assertEqual(len(toutes), 1)
        self.assertTrue(toutes[0]["est_acquittee"])
        self.assertEqual(toutes[0]["motif_acquittement"], "Vérifié : deux achats distincts")

        # 4) Une NOUVELLE paire de doublons reste bien détectée malgré l'acquittement de la 1re !
        self._inserer_piece(2026, 102, "20/01/2026", "Essence", [("64210", 60.00, 0.0), ("51210", 0.0, 60.00)])
        self._inserer_piece(2026, 103, "20/01/2026", "Essence", [("64210", 60.00, 0.0), ("51210", 0.0, 60.00)])
        alertes_nouv = executer_controles_comptables(annee=2026, config_controles=cfg_dup)
        self.assertEqual(len(alertes_nouv), 1)

        # 5) Réactivation de la 1re alerte -> 2 alertes actives
        ok_re, msg_re = reactiver_alerte_controle(id_acquittement=toutes[0]["id_acquittement"], annee=2026)
        self.assertTrue(ok_re, msg_re)
        self.assertEqual(len(executer_controles_comptables(annee=2026, config_controles=cfg_dup)), 2)

        # 6) Garde-fou : impossible d'acquitter un contrôle structurel critique
        ok_refus, _ = acquitter_alerte_controle(
            {"controle_id": "pieces_desequilibrees", "titre": "Test", "detail": "Test"},
            annee=2026,
        )
        self.assertFalse(ok_refus)

    def test_tresorerie_du_pire_exclure_dettes_xml(self):
        """Vérifie le parsing XML de <tresorerie_du_pire exclure_dettes='...' /> et l'exclusion des dettes tiers."""
        import tempfile

        # 1) Parsing XML par défaut (config/tableau_bord.xml exclut 455)
        cfg_defaut = tdb_data.charger_config_tableau_bord_xml()
        self.assertIn("455", cfg_defaut["exclure_dettes_tiers"])

        # 2) Parsing XML personnalisé (racine + compte 5 chiffres) et XML invalide
        with tempfile.TemporaryDirectory() as tmpdir:
            xml_ok = os.path.join(tmpdir, "tdb_ok.xml")
            with open(xml_ok, "w", encoding="utf-8") as f:
                f.write(
                    "<tableau_bord>"
                    '<tresorerie_du_pire exclure_dettes="455, 40181" />'
                    "<budgets_surveilles />"
                    "</tableau_bord>"
                )
            cfg_ok = tdb_data.charger_config_tableau_bord_xml(xml_ok)
            self.assertEqual(cfg_ok["exclure_dettes_tiers"], ["455", "40181"])

            xml_sans = os.path.join(tmpdir, "tdb_sans.xml")
            with open(xml_sans, "w", encoding="utf-8") as f:
                f.write("<tableau_bord><budgets_surveilles /></tableau_bord>")
            cfg_sans = tdb_data.charger_config_tableau_bord_xml(xml_sans)
            self.assertEqual(cfg_sans["exclure_dettes_tiers"], [])

            xml_ko = os.path.join(tmpdir, "tdb_ko.xml")
            with open(xml_ko, "w", encoding="utf-8") as f:
                f.write(
                    '<tableau_bord><tresorerie_du_pire exclure_dettes="455,ABC" /></tableau_bord>'
                )
            with self.assertRaises(ValueError):
                tdb_data.charger_config_tableau_bord_xml(xml_ko)

        # 3) Calcul Trésorerie du pire avec 3 dettes tiers : 40100 (200 €), 40181 (500 €), 45510 (10000 €)
        self.inserer_compte_test("51210", "Banque Principale")
        self.inserer_compte_test("40100", "Fournisseur Eau", sens_naturel="C")
        self.inserer_compte_test("40181", "Dette interne LDDS", sens_naturel="C")
        self.inserer_compte_test("45510", "Compte courant associé", sens_naturel="C")
        self.inserer_compte_test("10100", "Capital", sens_naturel="C")
        self.inserer_compte_test("60610", "Eau")
        synchroniser_tiers_depuis_plan(2026)

        ok_cb, _, id_cb = creer_ou_maj_compte_bancaire(
            nom_banque="BNP",
            libelle="Compte Joint",
            iban="FR7630004000031234567890143",
            comptes_lies=["51210"],
        )
        self.assertTrue(ok_cb)
        definir_compte_principal(id_cb)

        self._inserer_piece(
            2026, 1, "01/01/2026", "Solde initial", [("51210", 3000.0, 0.0), ("10100", 0.0, 3000.0)]
        )
        m_401 = self._inserer_piece(
            2026, 2, "10/01/2026", "Facture eau", [("60610", 200.0, 0.0), ("40100", 0.0, 200.0)]
        )
        m_40181 = self._inserer_piece(
            2026, 3, "10/01/2026", "Avance interne", [("51210", 500.0, 0.0), ("40181", 0.0, 500.0)]
        )
        m_455 = self._inserer_piece(
            2026, 4, "10/01/2026", "Apport CCA", [("51210", 10000.0, 0.0), ("45510", 0.0, 10000.0)]
        )
        definir_echeance_mouvement(m_401[1], "25/01/2026")
        definir_echeance_mouvement(m_40181[1], "25/01/2026")
        definir_echeance_mouvement(m_455[1], "25/01/2026")

        # Sans exclusion : toutes les dettes (200 + 500 + 10000 = 10700)
        res_toutes = tdb_data.calculer_tresorerie_du_pire(
            annee=2026, date_ref=date(2026, 1, 15), exclure_comptes=[]
        )
        self.assertEqual(res_toutes["dettes_tiers"], Decimal("10700.00"))
        self.assertEqual(res_toutes["nb_dettes_tiers"], 3)

        # Avec exclusion racine "455" (défaut XML) : reste 200 + 500 = 700
        res_sans_455 = tdb_data.calculer_tresorerie_du_pire(
            annee=2026, date_ref=date(2026, 1, 15)
        )
        self.assertEqual(res_sans_455["dettes_tiers"], Decimal("700.00"))
        self.assertEqual(res_sans_455["nb_dettes_tiers"], 2)

        # Avec exclusion "455" + compte exact "40181" : reste uniquement 200
        res_cible = tdb_data.calculer_tresorerie_du_pire(
            annee=2026, date_ref=date(2026, 1, 15), exclure_comptes=["455", "40181"]
        )
        self.assertEqual(res_cible["dettes_tiers"], Decimal("200.00"))
        self.assertEqual(res_cible["nb_dettes_tiers"], 1)
        self.assertEqual(res_cible["tresorerie_pire"], Decimal("13300.00"))
