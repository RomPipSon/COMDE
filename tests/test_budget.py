from decimal import Decimal

import core.bdd as bdd
from modules.analyse.budget_data import (
    appliquer_equilibrage_budget,
    auditer_causes_desalignement_tresorerie,
    calculer_budget_pour_mois,
    calculer_decomposition_budget_periode,
    calculer_matrice_budget_12_mois,
    calculer_resume_revisions_budget,
    calculer_suivi_budget,
    calculer_synthese_12_mois,
    charger_echeances_abonnements_exercice,
    charger_moyennes_realise_n_moins_1,
    controler_alignement_budget_tresorerie,
    creer_ajustement_budget,
    definir_montant_budget,
    definir_report_budget_initial,
    dupliquer_modele_sur_exercice,
    lister_ajustements_budget,
    proposer_equilibrage_budget_periode,
    statut_equilibre_budget,
    supprimer_ajustement_budget,
)
from tests.base_test import BaseComptaTestCase


class TestBudgetPrevisionnel(BaseComptaTestCase):
    """Tests unitaires du Budget Prévisionnel (modèle mensuel type, 12 mois, suivi Prévu vs Réalisé)."""

    def setUp(self):
        super().setUp()
        for cid, lib in (
            ("10100", "Patrimoine initial"),
            ("16411", "Emprunt ALPAF"),
            ("27110", "Epargne de précaution"),
            ("51210", "CCJ BNP"),
            ("60610", "Alimentaire"),
            ("64410", "Vacances"),
            ("66100", "Intérêts emprunt"),
            ("70100", "Salaires"),
        ):
            self.inserer_compte_test(cid, lib)

    def test_statut_equilibre_modele_duplication_et_affinage_mensuel(self):
        """Vérifie EXCÉDENT / ÉQUILIBRÉ / DÉFICIT, duplication 12 mois et affinage ponctuel."""
        self.assertEqual(statut_equilibre_budget(Decimal("0.00")), "ÉQUILIBRÉ")
        self.assertEqual(statut_equilibre_budget(Decimal("120.50")), "EXCÉDENT")
        self.assertEqual(statut_equilibre_budget(Decimal("-0.01")), "DÉFICIT")

        # Saisie du modèle mensuel type (mois=0) : 3000 - 1500 - 800 - 700 = 0 (ÉQUILIBRÉ)
        ok, _ = definir_montant_budget(2026, 0, "produits_encaissables", "70100", 3000.0)
        self.assertTrue(ok)
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 1500.0)
        definir_montant_budget(2026, 0, "remb_emprunts", "16411", 800.0)
        definir_montant_budget(2026, 0, "achats_immo_fin", "27110", 700.0)

        bm0 = calculer_budget_pour_mois(2026, 0)
        self.assertEqual(bm0["valeurs"]["caf_brute"], Decimal("1500.00"))
        self.assertEqual(bm0["valeurs"]["caf_nette"], Decimal("700.00"))
        self.assertEqual(bm0["flux_prevu"], Decimal("0.00"))
        self.assertEqual(bm0["statut"], "ÉQUILIBRÉ")

        # Duplication sur les 12 mois
        ok_dup, msg_dup = dupliquer_modele_sur_exercice(2026, ecraser=True)
        self.assertTrue(ok_dup, msg_dup)

        # Duplication sélective sur les mois restants (Juillet..Décembre) ne doit pas écraser Janvier..Juin
        definir_montant_budget(2026, 3, "charges_decaissables", "60610", 1650.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 1550.0)
        ok_part, _ = dupliquer_modele_sur_exercice(2026, mois_cibles=list(range(7, 13)), ecraser=True)
        self.assertTrue(ok_part)
        self.assertEqual(calculer_budget_pour_mois(2026, 3)["valeurs"]["charges_decaissables"], Decimal("1650.00"))
        self.assertEqual(calculer_budget_pour_mois(2026, 7)["valeurs"]["charges_decaissables"], Decimal("1550.00"))
        # Remise à 1500 sur modèle + 12 mois pour la suite du scénario
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 1500.0)
        dupliquer_modele_sur_exercice(2026, ecraser=True)

        # Affinage ponctuel d'août (+1200 € vacances -> DÉFICIT) et juin (épargne 0 -> EXCÉDENT)
        definir_montant_budget(2026, 8, "charges_decaissables", "64410", 1200.0)
        definir_montant_budget(2026, 6, "achats_immo_fin", "27110", 0.0)

        # Le modèle type (mois=0) ne doit pas avoir bougé
        self.assertEqual(calculer_budget_pour_mois(2026, 0)["statut"], "ÉQUILIBRÉ")

        # Ajout d'une trésorerie initiale [AN] de 5000 €
        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle, type_op) VALUES (2026, 1, '01/01/2026', 'Bilan ouverture', 'OUVERTURE');"
        )
        id_an = cur.lastrowid
        cur.execute(
            "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, '51210', 5000.0, 0.0, 0);",
            (id_an,),
        )
        cur.execute(
            "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, '10100', 0.0, 5000.0, 0);",
            (id_an,),
        )
        conn.commit()
        conn.close()

        synth = calculer_synthese_12_mois(2026)
        self.assertEqual(synth["treso_initiale"], Decimal("5000.00"))
        self.assertEqual(synth["mois"][0]["statut"], "ÉQUILIBRÉ")   # Janvier
        self.assertEqual(synth["mois"][5]["statut"], "EXCÉDENT")    # Juin (+700)
        self.assertEqual(synth["mois"][5]["flux_prevu"], Decimal("700.00"))
        self.assertEqual(synth["mois"][7]["statut"], "DÉFICIT")     # Août (-1200)
        self.assertEqual(synth["mois"][7]["flux_prevu"], Decimal("-1200.00"))
        # Flux annuel = +700 - 1200 = -500 (DÉFICIT), Tréso fin d'année = 4500
        self.assertEqual(synth["total_flux"], Decimal("-500.00"))
        self.assertEqual(synth["statut_annuel"], "DÉFICIT")
        self.assertEqual(synth["treso_finale_prevue"], Decimal("4500.00"))

    def test_suivi_budget_prevu_vs_realise(self):
        """Vérifie le comparatif Prévu vs Réalisé et le drill-down par compte sur un mois."""
        definir_montant_budget(2026, 0, "produits_encaissables", "70100", 3000.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 1000.0)
        dupliquer_modele_sur_exercice(2026, ecraser=True)

        # Opérations réelles de janvier : salaire 3100 €, alimentaire 1200 €
        self.inserer_operation_test(
            "05/01/2026",
            "Salaire janvier",
            [("51210", 3100.0, 0.0), ("70100", 0.0, 3100.0)],
            num_piece=1,
        )
        self.inserer_operation_test(
            "12/01/2026",
            "Courses janvier",
            [("60610", 1200.0, 0.0), ("51210", 0.0, 1200.0)],
            num_piece=2,
        )

        suivi = calculer_suivi_budget(
            annee=2026, date_debut="01/01/2026", date_fin="31/01/2026"
        )
        self.assertEqual(suivi["valeurs_prevues"]["produits_encaissables"], Decimal("3000.00"))
        self.assertEqual(suivi["valeurs_reelles"]["produits_encaissables"], Decimal("3100.00"))
        self.assertEqual(suivi["valeurs_prevues"]["charges_decaissables"], Decimal("1000.00"))
        self.assertEqual(suivi["valeurs_reelles"]["charges_decaissables"], Decimal("1200.00"))
        self.assertEqual(suivi["flux_prevu"], Decimal("2000.00"))
        self.assertEqual(suivi["statut_prevu"], "EXCÉDENT")
        self.assertEqual(suivi["flux_reel"], Decimal("1900.00"))
        self.assertEqual(suivi["statut_reel"], "EXCÉDENT")

        # Vérification du drill-down compte par compte sur charges_decaissables
        ligne_chg = next(l for l in suivi["lignes"] if l["id"] == "charges_decaissables")
        self.assertEqual(len(ligne_chg["details_comptes"]), 1)
        cpt_60610 = ligne_chg["details_comptes"][0]
        self.assertEqual(cpt_60610["id_compte"], "60610")
        self.assertEqual(cpt_60610["prevu"], Decimal("1000.00"))
        self.assertEqual(cpt_60610["realise"], Decimal("1200.00"))
        self.assertEqual(cpt_60610["ecart"], Decimal("200.00"))
        self.assertAlmostEqual(cpt_60610["pct"], 120.0, places=1)

        # Vérification mois entier dès qu'il est entamé (ex. 01/01 -> 23/11 = 11 mois entiers, sans prorata)
        suivi_nov = calculer_suivi_budget(
            annee=2026, date_debut="01/01/2026", date_fin="23/11/2026"
        )
        self.assertEqual(
            suivi_nov["valeurs_prevues"]["produits_encaissables"], Decimal("33000.00")
        )
        self.assertEqual(
            suivi_nov["valeurs_prevues"]["charges_decaissables"], Decimal("11000.00")
        )

    def test_echeanciers_dynamiques_variables_et_modification_en_cours_annee(self):
        """Vérifie la couche dynamique Échéanciers : emprunt variable, dates début/fin, [VAR], et stabilité historique."""
        from modules.comptabilite.abonnements_data import (
            comptabiliser_echeance,
            creer_abonnement,
            modifier_echeance,
        )

        # 1. Abonnement démarrant en Juillet (200 €/mois sur 60610 -> 0 € Jan..Juin, 200 € Jul..Déc)
        ok_a, msg_a, id_abo_panier = creer_abonnement(
            "Panier bio", "01/07/2026", "31/12/2026", 5, 200.0, "60610", "51210", annee=2026
        )
        self.assertTrue(ok_a, msg_a)

        # 2. Emprunt multi-lignes (Janvier : 500 capital + 100 intérêts ; Février : 510 capital + 90 intérêts)
        ok_e, msg_e, id_abo_emp = creer_abonnement(
            "Emprunt ALPAF",
            "01/01/2026",
            "31/12/2026",
            10,
            600.0,
            "16411",
            "51210",
            annee=2026,
            lignes=[
                {"id_compte": "16411", "debit": 500.0, "credit": 0.0},
                {"id_compte": "66100", "debit": 100.0, "credit": 0.0},
                {"id_compte": "51210", "debit": 0.0, "credit": 600.0},
            ],
        )
        self.assertTrue(ok_e, msg_e)

        # Modifie ponctuellement l'échéance de Février (510 capital + 90 intérêts)
        conn = bdd.get_connection()
        id_ech_jan = conn.execute(
            "SELECT id_echeance FROM abonnements_echeances WHERE id_abonnement = ? AND annee = 2026 AND mois = 1;",
            (id_abo_emp,),
        ).fetchone()["id_echeance"]
        id_ech_fev = conn.execute(
            "SELECT id_echeance FROM abonnements_echeances WHERE id_abonnement = ? AND annee = 2026 AND mois = 2;",
            (id_abo_emp,),
        ).fetchone()["id_echeance"]
        conn.close()

        ok_mod, msg_mod = modifier_echeance(
            id_ech_fev,
            "10/02/2026",
            "Emprunt ALPAF (02/2026)",
            600.0,
            "16411",
            "51210",
            lignes=[
                {"id_compte": "16411", "debit": 510.0, "credit": 0.0},
                {"id_compte": "66100", "debit": 90.0, "credit": 0.0},
                {"id_compte": "51210", "debit": 0.0, "credit": 600.0},
            ],
        )
        self.assertTrue(ok_mod, msg_mod)

        # Ajout d'un complément manuel sur 60610 (100 €/mois) pour tester le compte mixte
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 100.0)
        dupliquer_modele_sur_exercice(2026, ecraser=True)

        # Vérification Modèle Type (mois=0) : moyenne mensuelle + drapeau [VAR]
        bm0 = calculer_budget_pour_mois(2026, 0)
        # 60610 : 6*200/12 = 100 € abonn. + 100 € complément = 200 € ; 66100 : (11*100+90)/12 = 99.17 €
        self.assertEqual(bm0["valeurs"]["charges_decaissables"], Decimal("299.17"))
        rub_chg0 = next(l for l in bm0["lignes"] if l["id"] == "charges_decaissables")
        self.assertTrue(rub_chg0["est_variable_abo"])

        # Vérification mois par mois : Janvier vs Février vs Juillet
        bm_jan = calculer_budget_pour_mois(2026, 1)
        self.assertEqual(bm_jan["valeurs"]["remb_emprunts"], Decimal("500.00"))
        self.assertEqual(bm_jan["valeurs"]["charges_decaissables"], Decimal("200.00"))  # 100 compl + 100 intérêts

        bm_fev = calculer_budget_pour_mois(2026, 2)
        self.assertEqual(bm_fev["valeurs"]["remb_emprunts"], Decimal("510.00"))
        self.assertEqual(bm_fev["valeurs"]["charges_decaissables"], Decimal("190.00"))  # 100 compl + 90 intérêts

        bm_jul = calculer_budget_pour_mois(2026, 7)
        self.assertEqual(bm_jul["valeurs"]["charges_decaissables"], Decimal("400.00"))  # 100 compl + 200 panier + 100 int

        # Vérification Matrice 12 mois
        mat = calculer_matrice_budget_12_mois(2026)
        l_16411 = next(l for l in mat["lignes"] if l["type"] == "compte" and l["id_compte"] == "16411")
        self.assertEqual(l_16411["valeurs_mois"][0], Decimal("500.00"))
        self.assertEqual(l_16411["valeurs_mois"][1], Decimal("510.00"))
        self.assertTrue(l_16411["est_variable_abo"])

        # Stabilité historique : comptabiliser Janvier puis désactiver l'emprunt -> Janvier reste 500/100, Février passe à 0
        ok_gen, msg_gen, _ = comptabiliser_echeance(id_ech_jan)
        self.assertTrue(ok_gen, msg_gen)
        conn = bdd.get_connection()
        conn.execute("UPDATE abonnements SET actif = 0 WHERE id_abonnement = ?;", (id_abo_emp,))
        conn.commit()
        conn.close()

        self.assertEqual(calculer_budget_pour_mois(2026, 1)["valeurs"]["remb_emprunts"], Decimal("500.00"))
        self.assertEqual(calculer_budget_pour_mois(2026, 2)["valeurs"]["remb_emprunts"], Decimal("0.00"))

        # Vérification duplication ecraser=False (compléter uniquement cases vides)
        definir_montant_budget(2026, 8, "charges_decaissables", "60610", 350.0)  # affinage août
        definir_montant_budget(2026, 0, "charges_decaissables", "64410", 50.0)   # nouveau poste
        ok_nc, _ = dupliquer_modele_sur_exercice(2026, ecraser=False)
        self.assertTrue(ok_nc)
        bm_aout = calculer_budget_pour_mois(2026, 8)
        # 60610 garde son affinage 350 + 200 panier = 550 ; 64410 reçoit 50 -> total 600
        self.assertEqual(bm_aout["valeurs"]["charges_decaissables"], Decimal("600.00"))

    def test_controle_alignement_budget_tresorerie_complet(self):
        """Vérifie le contrôle d'alignement Budget <-> Trésorerie (enveloppes 517, emprunt, et détection d'écart)."""
        from modules.comptabilite.abonnements_data import creer_abonnement

        self.inserer_compte_test("51710", "Epargne Entretien")
        self.inserer_compte_test("68110", "Dotation amortissements")

        # Échéances alignées : charge 60610 + virement interne 51210->51710 (impact tréso 0 = impact budget 0)
        creer_abonnement("Alim", "01/01/2026", "31/12/2026", 5, 150.0, "60610", "51210", annee=2026)
        creer_abonnement("Env Voiture", "01/01/2026", "31/12/2026", 5, 60.0, "51710", "51210", annee=2026)

        ctrl_ok = controler_alignement_budget_tresorerie(2026)
        self.assertTrue(ctrl_ok["est_aligne"])
        self.assertEqual(ctrl_ok["anomalies_echeances"], [])
        self.assertEqual(ctrl_ok["ecart_bouclage_treso"], Decimal("0.00"))

        # Ajout d'une échéance incohérente (68110 exclu du XML contre 51210)
        creer_abonnement("Dotation Bank", "01/01/2026", "31/01/2026", 15, 75.0, "68110", "51210", annee=2026)
        ctrl_ko = controler_alignement_budget_tresorerie(2026)
        self.assertFalse(ctrl_ko["est_aligne"])
        self.assertEqual(len(ctrl_ko["anomalies_echeances"]), 1)
        self.assertEqual(ctrl_ko["anomalies_echeances"][0]["ecart"], Decimal("75.00"))

        # Audit automatique des causes : pièce au Journal avec compte hors XML (68110) + AN mal typé (11000 au 01/01)
        self.inserer_compte_test("11000", "Report à nouveau")
        self.inserer_operation_test(
            "01/01/2026",
            "Reprise solde oubliée AN",
            [("51210", 500.0, 0.0), ("11000", 0.0, 500.0)],
            num_piece=10,
        )
        self.inserer_operation_test(
            "15/03/2026",
            "Dotation passée par banque",
            [("68110", 120.0, 0.0), ("51210", 0.0, 120.0)],
            num_piece=11,
        )

        audit = auditer_causes_desalignement_tresorerie(2026)
        self.assertFalse(audit["controle"]["est_aligne"])
        self.assertTrue(audit["ecart_reel_explique_100pct"])
        self.assertEqual(len(audit["pieces_fautives"]), 2)
        codes_pieces = {p["num_piece"]: p["code_cause"] for p in audit["pieces_fautives"]}
        self.assertEqual(codes_pieces[10], "AN_MAL_TYPE")
        self.assertEqual(codes_pieces[11], "COMPTE_HORS_PERIMETRE_XML")
        self.assertEqual(len(audit["anomalies_echeances"]), 1)
        self.assertEqual(audit["anomalies_echeances"][0]["code_cause"], "COMPTE_HORS_PERIMETRE_XML")

    def test_report_budget_initial_premiere_annee(self):
        """Vérifie la saisie manuelle (+/- et effacement) des reliquats initiaux sur Janvier (1re année)."""
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 400.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "64410", 100.0)
        dupliquer_modele_sur_exercice(2026, ecraser=True)

        # Report initial positif (+350 € sur 64410) et négatif (-80 € sur 60610)
        ok1, msg1 = definir_report_budget_initial(2026, "charges_decaissables", "64410", 350.0)
        self.assertTrue(ok1, msg1)
        ok2, msg2 = definir_report_budget_initial(2026, "charges_decaissables", "60610", -80.0)
        self.assertTrue(ok2, msg2)

        # Préservé après duplication [G] (ecraser=True)
        dupliquer_modele_sur_exercice(2026, ecraser=True)
        bm_jan = calculer_budget_pour_mois(2026, 1)
        # 400 - 80 + 100 + 350 = 770 € en Janvier ; Février reste à 500 €
        self.assertEqual(bm_jan["valeurs"]["charges_decaissables"], Decimal("770.00"))
        self.assertEqual(calculer_budget_pour_mois(2026, 2)["valeurs"]["charges_decaissables"], Decimal("500.00"))

        # Effacement à 0 €
        ok3, _ = definir_report_budget_initial(2026, "charges_decaissables", "60610", 0.0)
        self.assertTrue(ok3)
        self.assertEqual(calculer_budget_pour_mois(2026, 1)["valeurs"]["charges_decaissables"], Decimal("850.00"))

    def test_ajustements_ponctuels_traces_et_equilibrage_auto_charges(self):
        """Vérifie la couche budget_ajustements (+/- + motif) et l'équilibrage auto sur charges_decaissables."""
        # 1. Modèle type dupliqué sur 12 mois : 60610 = 400 €/m, 64410 = 200 €/m, 16411 = 500 €/m
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 400.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "64410", 200.0)
        definir_montant_budget(2026, 0, "remb_emprunts", "16411", 500.0)
        dupliquer_modele_sur_exercice(2026, ecraser=True)

        # 2. Ajustements ponctuels sur Mars (+150 € révision, -50 € remise)
        ok_a1, msg_a1 = creer_ajustement_budget(
            2026, 3, "charges_decaissables", "64410", 150.0, motif="Révision voiture"
        )
        self.assertTrue(ok_a1, msg_a1)
        ok_a2, msg_a2 = creer_ajustement_budget(
            2026, 3, "charges_decaissables", "64410", -50.0, motif="Remise fidélité"
        )
        self.assertTrue(ok_a2, msg_a2)

        # Préservé après duplication [G] (ecraser=True)
        dupliquer_modele_sur_exercice(2026, ecraser=True)
        bm_mars = calculer_budget_pour_mois(2026, 3)
        # 60610 (400) + 64410 (200 + 150 - 50 = 300) = 700 € en Mars ; Avril reste à 600 €
        self.assertEqual(bm_mars["valeurs"]["charges_decaissables"], Decimal("700.00"))
        self.assertEqual(calculer_budget_pour_mois(2026, 4)["valeurs"]["charges_decaissables"], Decimal("600.00"))

        hist = lister_ajustements_budget(2026, mois=3, id_compte="64410")
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[0]["motif"], "Remise fidélité")

        # Suppression d'un ajustement -> Mars passe à 750 €
        ok_sup, _ = supprimer_ajustement_budget(hist[0]["id_ajustement"])
        self.assertTrue(ok_sup)
        self.assertEqual(calculer_budget_pour_mois(2026, 3)["valeurs"]["charges_decaissables"], Decimal("750.00"))

        # 3. Équilibrage auto en fin de Janvier (uniquement sur charges_decaissables)
        #    Janvier prévu : 60610 = 400, 64410 = 200, 16411 = 500
        #    Janvier réalisé : 60610 = 480 (dépassement +80), 64410 = 50 (excédent 150), 16411 = 0 (hors périmètre !)
        self.inserer_operation_test(
            "15/01/2026",
            "Dépenses Janvier",
            [
                ("60610", 480.0, 0.0),
                ("64410", 50.0, 0.0),
                ("51210", 0.0, 530.0),
            ],
            num_piece=1,
        )
        plan = proposer_equilibrage_budget_periode(
            2026, "01/01/2026", "31/01/2026", libelle_periode="Janvier 2026"
        )
        self.assertEqual(plan["total_depassements"], Decimal("80.00"))
        self.assertEqual(plan["total_excedents"], Decimal("150.00"))
        self.assertEqual(plan["total_couvert"], Decimal("80.00"))
        self.assertEqual(plan["reste_non_couvert"], Decimal("0.00"))
        self.assertEqual(len(plan["propositions"]), 1)
        p0 = plan["propositions"][0]
        self.assertEqual(p0["id_compte_source"], "64410")
        self.assertEqual(p0["id_compte_cible"], "60610")
        self.assertEqual(p0["montant"], Decimal("80.00"))

        # Application des transferts proposés -> le dépassement sur 60610 tombe à 0.00 € !
        ok_eq, msg_eq, nb_eq = appliquer_equilibrage_budget(2026, plan["propositions"])
        self.assertTrue(ok_eq, msg_eq)
        self.assertEqual(nb_eq, 1)

        suivi_apres = calculer_suivi_budget(2026, "01/01/2026", "31/01/2026")
        rub_chg = next(l for l in suivi_apres["lignes"] if l["id"] == "charges_decaissables")
        c_60610 = next(c for c in rub_chg["details_comptes"] if c["id_compte"] == "60610")
        self.assertEqual(c_60610["prevu"], Decimal("480.00"))
        self.assertEqual(c_60610["ecart"], Decimal("0.00"))

        # 4. Vérification du résumé Révisions (Initial vs Révisé)
        rev = calculer_resume_revisions_budget(2026)
        self.assertEqual(rev["nb_ajustements"], 1)   # +150 € restant sur 64410 en Mars
        self.assertEqual(rev["nb_transferts"], 1)    # 1 transfert d'équilibrage
        self.assertEqual(rev["impact_flux_ajustements"], Decimal("-150.00"))
        self.assertEqual(
            rev["flux_revise_annuel"] - rev["flux_initial_annuel"],
            Decimal("-150.00"),
        )

        # 5. Vérification des moyennes réalisées N-1 (sur 2027 à partir du réalisé 2026)
        from modules.exercices.exercice_data import initialiser_nouvel_exercice_contexte

        self.assertEqual(charger_moyennes_realise_n_moins_1(2026), {})  # 2025 inexistant
        ok_init, msg_init = initialiser_nouvel_exercice_contexte(2027, 2026)
        self.assertTrue(ok_init, msg_init)
        moy_n1 = charger_moyennes_realise_n_moins_1(2027)
        # 60610 réalisé en 2026 = 480 € -> 480 / 12 = 40.00 €/mois
        self.assertEqual(moy_n1[("charges_decaissables", "60610")], Decimal("40.00"))

        # 6. Vérification de la vue Décomposition 5 couches sur l'exercice complet
        decomp = calculer_decomposition_budget_periode(2026, "01/01/2026", "31/12/2026")
        rub_d = next(l for l in decomp["lignes"] if l["id"] == "charges_decaissables")
        c_64410_d = next(c for c in rub_d["details_comptes"] if c["id_compte"] == "64410")
        self.assertEqual(c_64410_d["hors_abonn"], Decimal("2400.00"))
        self.assertEqual(c_64410_d["ajustements"], Decimal("150.00"))
        self.assertEqual(c_64410_d["transferts"], Decimal("-80.00"))
        self.assertEqual(c_64410_d["total"], Decimal("2470.00"))

    def test_cloture_transfert_modele_et_reliquats_positifs_negatifs_sur_janvier(self):
        """Vérifie : init ne copie pas le budget ; clôture transfère mois=0 et reporte reliquats +/- sur Janvier N+1."""
        from modules.exercices.cloture_data import executer_cloture_definitive
        from modules.exercices.exercice_data import initialiser_nouvel_exercice_contexte
        from modules.analyse.budget_data import (
            charger_budget_mois,
            charger_reports_budget_janvier,
        )

        # Comptes de résultat nécessaires pour la clôture
        self.inserer_compte_test("12000", "Résultat bénéfice", sens_naturel="C")
        self.inserer_compte_test("12900", "Résultat perte", sens_naturel="D")

        # 1. Budget sur 2026 : modèle type (mois=0) puis dupliqué sur les 12 mois
        #    70100 : prévu 1000/mois (12 000/an)
        #    60610 : prévu 500/mois (6 000/an)
        #    64410 : prévu 100/mois (1 200/an)
        definir_montant_budget(2026, 0, "produits_encaissables", "70100", 1000.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 500.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "64410", 100.0)
        dupliquer_modele_sur_exercice(2026, ecraser=True)

        # 2. Initialisation de 2027 : NE DOIT PAS copier le budget
        ok_init, msg_init = initialiser_nouvel_exercice_contexte(2027, 2026)
        self.assertTrue(ok_init, msg_init)
        self.assertEqual(charger_budget_mois(2027, 0), {})

        # 3. Réalisé sur 2026 :
        #    70100 réalisé = 12 000 (reliquat = 0)
        #    60610 réalisé = 5 500  (reliquat POSITIF = +500 €)
        #    64410 réalisé = 1 500  (reliquat NÉGATIF = -300 €)
        self.inserer_operation_test(
            "15/06/2026",
            "Revenus annuels",
            [("51210", 12000.0, 0.0), ("70100", 0.0, 12000.0)],
            num_piece=1,
        )
        self.inserer_operation_test(
            "20/06/2026",
            "Charges annuelles",
            [
                ("60610", 5500.0, 0.0),
                ("64410", 1500.0, 0.0),
                ("51210", 0.0, 7000.0),
            ],
            num_piece=2,
        )

        # 4. Clôture de 2026 avec report budgétaire
        ok_cl, msg_cl = executer_cloture_definitive(2026, reporter_budget=True)
        self.assertTrue(ok_cl, msg_cl)

        # Verrouillage du budget sur 2026 clôturé
        ok_modif, _ = definir_montant_budget(2026, 0, "charges_decaissables", "60610", 999.0)
        self.assertFalse(ok_modif)

        # Modèle mensuel type (mois=0) transféré sur 2027
        modele_2027 = charger_budget_mois(2027, 0)
        self.assertEqual(modele_2027[("produits_encaissables", "70100")], Decimal("1000.00"))
        self.assertEqual(modele_2027[("charges_decaissables", "60610")], Decimal("500.00"))
        self.assertEqual(modele_2027[("charges_decaissables", "64410")], Decimal("100.00"))

        # Reliquats positifs (+500) et négatifs (-300) présents sur Janvier 2027
        reports_2027 = charger_reports_budget_janvier(2027)
        self.assertEqual(reports_2027[("charges_decaissables", "60610")], Decimal("500.00"))
        self.assertEqual(reports_2027[("charges_decaissables", "64410")], Decimal("-300.00"))
        self.assertNotIn(("produits_encaissables", "70100"), reports_2027)

        # Même après duplication du modèle type sur les 12 mois de 2027, Janvier conserve ses reliquats !
        ok_dup27, _ = dupliquer_modele_sur_exercice(2027, ecraser=True)
        self.assertTrue(ok_dup27)

        janv_2027 = calculer_budget_pour_mois(2027, 1)
        self.assertEqual(janv_2027["nb_reports_janvier"], 2)
        # Charges décaissables Janvier 2027 = (500 + 100 saisis) + (+500 - 300 reports) = 800 €
        self.assertEqual(janv_2027["valeurs"]["charges_decaissables"], Decimal("800.00"))
        # Février 2027 = uniquement 500 + 100 = 600 € (sans les reports de Janvier)
        fev_2027 = calculer_budget_pour_mois(2027, 2)
        self.assertEqual(fev_2027["valeurs"]["charges_decaissables"], Decimal("600.00"))

    def test_matrice_budget_12_mois_avec_racines_et_tresorerie_cumulee(self):
        """Vérifie la vue matricielle 12 mois : hiérarchie racines/comptes, totaux, flux et trésorerie fin de mois."""
        from modules.analyse.budget_data import calculer_matrice_budget_12_mois

        # Ajout de comptes racines 2 et 3 chiffres
        self.inserer_compte_test("60", "ACHATS")
        self.inserer_compte_test("606", "ALIMENTAIRE")
        self.inserer_compte_test("64", "CHARGES PERSONNELLES")
        self.inserer_compte_test("644", "VACANCES")

        definir_montant_budget(2026, 0, "produits_encaissables", "70100", 2000.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 1000.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "64410", 500.0)
        dupliquer_modele_sur_exercice(2026, ecraser=True)
        # Août en déficit : +1000 € de vacances -> flux août = 2000 - 2500 = -500 €
        definir_montant_budget(2026, 8, "charges_decaissables", "64410", 1500.0)

        mat = calculer_matrice_budget_12_mois(2026, uniquement_non_nuls=True)
        types_presents = {l["type"] for l in mat["lignes"]}
        self.assertEqual(types_presents, {"rubrique", "racine", "compte", "total"})

        # Vérification des sous-totaux sur les racines 60 et 606
        rac_60 = next(l for l in mat["lignes"] if l["type"] == "racine" and l["code"] == "60")
        self.assertEqual(rac_60["valeurs_mois"][0], Decimal("1000.00"))
        self.assertEqual(rac_60["total"], Decimal("12000.00"))

        rac_64 = next(l for l in mat["lignes"] if l["type"] == "racine" and l["code"] == "64")
        self.assertEqual(rac_64["valeurs_mois"][7], Decimal("1500.00"))  # Août

        # Vérification flux mensuel et trésorerie cumulée
        self.assertEqual(mat["flux_mois"][0], Decimal("500.00"))    # Janvier : +500
        self.assertEqual(mat["flux_mois"][7], Decimal("-500.00"))   # Août : -500 (déficit)
        # Tréso fin Janvier = 500, fin Juillet (7*500) = 3500, fin Août (3500-500) = 3000, fin Décembre = 5000
        self.assertEqual(mat["treso_fin_mois"][0], Decimal("500.00"))
        self.assertEqual(mat["treso_fin_mois"][6], Decimal("3500.00"))
        self.assertEqual(mat["treso_fin_mois"][7], Decimal("3000.00"))
        self.assertEqual(mat["treso_finale"], Decimal("5000.00"))

    def test_transferts_budgetaires_intra_inter_mois_atterrissage_et_exports_csv(self):
        """Vérifie les transferts (intra/inter-mois), l'atterrissage 31/12 et les exports CSV."""
        from datetime import date
        import os
        import tempfile
        from modules.analyse.budget_data import (
            calculer_atterrissage_exercice,
            creer_transfert_budget,
            exporter_matrice_budget_csv,
            lister_transferts_budget,
            supprimer_transfert_budget,
        )
        from modules.analyse.financement_data import calculer_tableau_financement
        from modules.analyse.moteur_etats import exporter_etat_financier_csv

        # Budget mensuel type : 2000 produits, 1000 alimentaire, 500 vacances -> flux = +500/mois (+6000/an)
        definir_montant_budget(2026, 0, "produits_encaissables", "70100", 2000.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 1000.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "64410", 500.0)
        dupliquer_modele_sur_exercice(2026, ecraser=True)

        # 1. Transfert intra-mois (Mars) : -200 € de 64410 vers 60610 (somme nulle sur Mars)
        ok1, msg1 = creer_transfert_budget(
            2026, 3, "charges_decaissables", "64410",
            3, "charges_decaissables", "60610",
            200.0, motif="Courses exceptionnelles Mars",
        )
        self.assertTrue(ok1, msg1)

        # 2. Transfert inter-mois : -300 € de 64410 (Juillet) vers 64410 (Août)
        ok2, msg2 = creer_transfert_budget(
            2026, 7, "charges_decaissables", "64410",
            8, "charges_decaissables", "64410",
            300.0, motif="Décalage vacances vers août",
        )
        self.assertTrue(ok2, msg2)

        hist = lister_transferts_budget(2026)
        self.assertEqual(len(hist), 2)

        # Mars : 60610 = 1200 (saisi 1000 + trf +200), 64410 = 300 (saisi 500 + trf -200), flux inchangé (+500)
        bm_mars = calculer_budget_pour_mois(2026, 3)
        self.assertEqual(bm_mars["flux_prevu"], Decimal("500.00"))
        cpts_mars = {
            c["id_compte"]: c
            for l in bm_mars["lignes"]
            if l["id"] == "charges_decaissables"
            for c in l["details_comptes"]
        }
        self.assertEqual(cpts_mars["60610"]["saisi"], Decimal("1000.00"))
        self.assertEqual(cpts_mars["60610"]["transfert_net"], Decimal("200.00"))
        self.assertEqual(cpts_mars["60610"]["montant"], Decimal("1200.00"))
        self.assertEqual(cpts_mars["64410"]["montant"], Decimal("300.00"))

        # Juillet : flux passe à +800 ; Août : flux passe à +200
        self.assertEqual(calculer_budget_pour_mois(2026, 7)["flux_prevu"], Decimal("800.00"))
        self.assertEqual(calculer_budget_pour_mois(2026, 8)["flux_prevu"], Decimal("200.00"))

        # 3. Atterrissage (Forecast) au 30/06/2026 :
        #    Réalisé S1 : 12 000 € produits, 10 000 € charges -> flux S1 réel = +2000 (au lieu de +3000 prévu)
        #    Reste prévu S2 (Juil..Déc) : flux S2 prévu = +3000
        #    Atterrissage 31/12 attendu = +5000 € (écart -1000 € vs budget annuel +6000 €)
        self.inserer_operation_test(
            "15/03/2026",
            "Revenus S1",
            [("51210", 12000.0, 0.0), ("70100", 0.0, 12000.0)],
            num_piece=1,
        )
        self.inserer_operation_test(
            "20/04/2026",
            "Charges S1",
            [("60610", 10000.0, 0.0), ("51210", 0.0, 10000.0)],
            num_piece=2,
        )
        att = calculer_atterrissage_exercice(2026, date_reference=date(2026, 6, 30))
        self.assertEqual(att["flux_atterrissage"], Decimal("5000.00"))
        self.assertEqual(att["treso_budget_fin_an"], Decimal("6000.00"))
        self.assertEqual(att["treso_atterrissage_fin_an"], Decimal("5000.00"))
        self.assertEqual(att["ecart_treso_fin_an"], Decimal("-1000.00"))
        self.assertEqual(att["statut_atterrissage"], "EXCÉDENT")

        # 4. Suppression d'un transfert -> retour immédiat au budget initial de Mars
        id_trf_mars = next(t["id_transfert"] for t in hist if t["mois_source"] == 3)
        ok_del, _ = supprimer_transfert_budget(id_trf_mars)
        self.assertTrue(ok_del)
        self.assertEqual(len(lister_transferts_budget(2026)), 1)

        # 5. Exports CSV (Matrice 12 mois + État financier)
        with tempfile.TemporaryDirectory() as tmpdir:
            ok_csv1, msg_csv1 = exporter_matrice_budget_csv(2026, dossier=tmpdir)
            self.assertTrue(ok_csv1, msg_csv1)
            etat_fin = calculer_tableau_financement(2026)
            ok_csv2, msg_csv2 = exporter_etat_financier_csv(etat_fin, dossier=tmpdir)
            self.assertTrue(ok_csv2, msg_csv2)
            fichiers = os.listdir(tmpdir)
            self.assertEqual(len(fichiers), 2)

    def test_atterrissage_date_simulee_et_coherence_treso_nette(self):
        """Vérifie que l'atterrissage et les périodes utilisent la date simulée et que Tréso Nette est cohérente."""
        from datetime import date

        import core.session as session
        from modules.analyse.budget_data import calculer_atterrissage_exercice
        from modules.comptabilite.journal_data import basculer_type_operation_ouverture
        from utils.periodes import obtenir_bornes_periode

        # Trésorerie d'ouverture 5 000 € en 2026
        id_an = self.inserer_operation_test(
            "01/01/2026",
            "À-nouveaux ouverture",
            [("51210", 5000.0, 0.0), ("10100", 0.0, 5000.0)],
            num_piece=1,
        )
        ok_an, _ = basculer_type_operation_ouverture(id_an)
        self.assertTrue(ok_an)
        # Budget mensuel type : +1 000 € produits, -400 € charges -> +600 €/mois (+7 200 €/an)
        definir_montant_budget(2026, 0, "produits_encaissables", "70100", 1000.0)
        definir_montant_budget(2026, 0, "charges_decaissables", "60610", 400.0)
        dupliquer_modele_sur_exercice(2026)

        # Réalisé Janvier : +1 100 € produits, -500 € charges -> flux réel Janvier = +600 €
        self.inserer_operation_test(
            "15/01/2026",
            "Revenus Janvier",
            [("51210", 1100.0, 0.0), ("70100", 0.0, 1100.0)],
            num_piece=2,
        )
        self.inserer_operation_test(
            "20/01/2026",
            "Charges Janvier",
            [("60610", 500.0, 0.0), ("51210", 0.0, 500.0)],
            num_piece=3,
        )

        try:
            # 1. Date simulée avant l'exercice (exercice futur) :
            #    Trésorerie Nette : RÉAL. DATE = 5 000 €, RESTE PRÉV = 7 200 €, ATTERR. = 12 200 €
            session.definir_date_simulee(date(2025, 11, 27))
            att_futur = calculer_atterrissage_exercice(2026)
            self.assertEqual(att_futur["date_coupure"], "01/01/2026")
            tn_futur = next(l for l in att_futur["lignes"] if l["id"] == "treso_nette")
            self.assertEqual(tn_futur["realise_a_date"], Decimal("5000.00"))
            self.assertEqual(tn_futur["prevu_restant"], Decimal("7200.00"))
            self.assertEqual(tn_futur["atterrissage"], Decimal("12200.00"))

            # 2. Date simulée au 31/01/2026 :
            #    Période A_CE_JOUR suit la date simulée (01/01/2026 -> 31/01/2026)
            session.definir_date_simulee(date(2026, 1, 31))
            d_deb, d_fin, _ = obtenir_bornes_periode(2026, mode="A_CE_JOUR")
            self.assertEqual((d_deb, d_fin), ("01/01/2026", "31/01/2026"))

            #    Atterrissage au 31/01/2026 :
            #    RÉAL. DATE Tréso Nette = 5 000 + 600 = 5 600 €
            #    RESTE PRÉV Tréso Nette = 11 mois × 600 = 6 600 €
            #    ATTERR. 31/12 = 12 200 €
            att_jan = calculer_atterrissage_exercice(2026)
            self.assertEqual(att_jan["date_coupure"], "31/01/2026")
            tn_jan = next(l for l in att_jan["lignes"] if l["id"] == "treso_nette")
            self.assertEqual(tn_jan["realise_a_date"], Decimal("5600.00"))
            self.assertEqual(tn_jan["prevu_restant"], Decimal("6600.00"))
            self.assertEqual(tn_jan["atterrissage"], Decimal("12200.00"))
        finally:
            session.definir_date_simulee(None)

    def test_fongibilite_budget_4_passes_sanctuarises_et_relais_51240(self):
        """Vérifie la fongibilité en 4 passes (famille 3c -> chapitre 2c -> inter -> relais 51240) et les sanctuarisés."""
        from modules.analyse.budget_data import (
            appliquer_equilibrage_budget,
            proposer_equilibrage_budget_periode,
        )

        from modules.comptabilite.journal_data import chercher_libelle_compte

        for cid, lib, sens in [
            ("51210", "CCJ BNP", "D"),
            ("51240", "Excédent de trésorerie", "D"),
            ("10100", "Capital", "C"),
            ("64321", "Restaurant", "D"),
            ("64331", "Cinéma", "D"),
            ("64510", "Habillement", "D"),
            ("60641", "Courses alimentaires", "D"),
            ("63510", "Impôt sur le revenu", "D"),
        ]:
            if not chercher_libelle_compte(cid, annee=2026):
                self.inserer_compte_test(cid, lib, sens_naturel=sens)

        # Réserve 51240 initiale = 500 €
        self.inserer_operation_test(
            "01/01/2026",
            "Dotation 51240",
            [("51240", 500.0, 0.0), ("10100", 0.0, 500.0)],
            num_piece=1,
        )

        # Budget Janvier :
        # - 64321 Restaurant : prévu 100 €, réalisé 350 € -> dépassement = 250 €
        # - 64331 Cinéma (même famille 643) : prévu 80 €, réalisé 0 € -> dispo 80 € (Passe 1)
        # - 64510 Habillement (même chapitre 64) : prévu 60 €, réalisé 0 € -> dispo 60 € (Passe 2)
        # - 60641 Courses (inter-chapitres) : prévu 40 €, réalisé 0 € -> dispo 40 € (Passe 3)
        # - 63510 Impôt (SANCTUARISÉ !) : prévu 300 €, réalisé 0 € -> NE DOIT PAS ÊTRE PRÉLEVÉ
        # Total fongible = 80 + 60 + 40 = 180 € -> Reliquat 70 € couvert par 51240 (Passe 4) !
        definir_montant_budget(2026, 1, "charges_decaissables", "64321", 100.0)
        definir_montant_budget(2026, 1, "charges_decaissables", "64331", 80.0)
        definir_montant_budget(2026, 1, "charges_decaissables", "64510", 60.0)
        definir_montant_budget(2026, 1, "charges_decaissables", "60641", 40.0)
        definir_montant_budget(2026, 1, "charges_decaissables", "63510", 300.0)

        self.inserer_operation_test(
            "15/01/2026",
            "Resto",
            [("64321", 350.0, 0.0), ("51210", 0.0, 350.0)],
            num_piece=2,
        )

        plan = proposer_equilibrage_budget_periode(
            annee=2026,
            date_debut="01/01/2026",
            date_fin="31/01/2026",
            libelle_periode="Janvier 2026",
        )
        props = plan["propositions"]
        self.assertEqual(len(props), 4)
        # Vérifie l'ordre strict des 4 passes : FAMILLE -> CHAPITRE -> INTER -> TRESO_51240
        self.assertEqual([p["passe"] for p in props], ["FAMILLE", "CHAPITRE", "INTER", "TRESO_51240"])
        self.assertEqual(
            [(p["id_compte_source"], p["montant"]) for p in props],
            [
                ("64331", Decimal("80.00")),
                ("64510", Decimal("60.00")),
                ("60641", Decimal("40.00")),
                ("51240", Decimal("70.00")),
            ],
        )
        # 63510 sanctuarisé jamais ponctionné
        self.assertEqual(plan["nb_comptes_sanctuarises"], 1)
        self.assertEqual(plan["total_excedents_sanctuarises"], Decimal("300.00"))
        self.assertEqual(plan["solde_excedent_treso"], Decimal("500.00"))
        self.assertEqual(plan["solde_excedent_treso_apres"], Decimal("430.00"))
        self.assertEqual(plan["reste_non_couvert"], Decimal("0.00"))

        # Application avec virement comptable 51240 -> 51210
        ok, msg, nb = appliquer_equilibrage_budget(2026, props, generer_virement_51240=True)
        self.assertTrue(ok, msg)
        self.assertEqual(nb, 4)
        self.assertIn("51240->51210", msg)

    def test_commentaires_budget_par_compte_5_chiffres(self):
        """Vérifie l'ajout, la mise à jour et l'effacement d'un commentaire par compte 5 chiffres."""
        from modules.analyse.budget_data import (
            charger_commentaires_budget,
            definir_commentaire_budget,
        )

        ok, _ = definir_commentaire_budget(2026, "70110", "Salaires Romain + Épouse (hors télétravail)")
        self.assertTrue(ok)
        comms = charger_commentaires_budget(2026)
        self.assertEqual(comms.get("70110"), "Salaires Romain + Épouse (hors télétravail)")

        # Mise à jour
        ok2, _ = definir_commentaire_budget(2026, "70110", "Base modèle 12 mois")
        self.assertTrue(ok2)
        self.assertEqual(charger_commentaires_budget(2026).get("70110"), "Base modèle 12 mois")

        # Effacement (chaîne vide)
        ok3, _ = definir_commentaire_budget(2026, "70110", "")
        self.assertTrue(ok3)
        self.assertNotIn("70110", charger_commentaires_budget(2026))

    def test_vues_comptes_budget_5c_racines_complet(self):
        """Vérifie les 3 vues (5C, RACINES multi-niveaux, COMPLET) et l'agrégation exacte."""
        from modules.analyse.budget_data import (
            construire_lignes_vue_comptes_budget,
        )

        lib_rac = {"60": "ACHATS", "606": "ALIMENTAIRE", "64": "PERSONNEL", "643": "LOISIRS"}
        items_5c = [
            {
                "id_compte": "60641",
                "libelle": "Courses",
                "ech": Decimal("0"),
                "est_var": False,
                "saisi": Decimal("400"),
                "ajust": Decimal("50"),
                "trf": Decimal("-20"),
                "ponct": Decimal("30"),
                "report": Decimal("0"),
                "moy_n1": Decimal("380"),
                "montant": Decimal("430"),
                "commentaire": "",
            },
            {
                "id_compte": "60642",
                "libelle": "Cantine",
                "ech": Decimal("0"),
                "est_var": False,
                "saisi": Decimal("40"),
                "ajust": Decimal("0"),
                "trf": Decimal("20"),
                "ponct": Decimal("20"),
                "report": Decimal("0"),
                "moy_n1": Decimal("40"),
                "montant": Decimal("60"),
                "commentaire": "",
            },
            {
                "id_compte": "64321",
                "libelle": "Restaurant",
                "ech": Decimal("0"),
                "est_var": False,
                "saisi": Decimal("0"),
                "ajust": Decimal("0"),
                "trf": Decimal("0"),
                "ponct": Decimal("0"),
                "report": Decimal("0"),
                "moy_n1": Decimal("0"),
                "montant": Decimal("0"),
                "commentaire": "",
            },
        ]

        # Vue 5C : 3 comptes (2 non nuls)
        v_5c = construire_lignes_vue_comptes_budget(items_5c, lib_rac, mode_vue="5C")
        self.assertEqual([x["id_compte"] for x in v_5c], ["60641", "60642", "64321"])

        # Vue RACINES (non nuls uniquement) : 60 et 606 uniquement, avec sommes exactes
        v_rac = construire_lignes_vue_comptes_budget(
            items_5c, lib_rac, mode_vue="RACINES", uniquement_non_nuls=True
        )
        self.assertEqual([x["id_compte"] for x in v_rac], ["60", "606"])
        self.assertTrue(all(x["est_racine"] for x in v_rac))
        self.assertEqual(v_rac[1]["saisi"], Decimal("440.00"))
        self.assertEqual(v_rac[1]["ajust"], Decimal("50.00"))
        self.assertEqual(v_rac[1]["trf"], Decimal("0.00"))
        self.assertEqual(v_rac[1]["montant"], Decimal("490.00"))

        # Vue COMPLET : ordre hiérarchique racines avant fils
        v_comp = construire_lignes_vue_comptes_budget(
            items_5c, lib_rac, mode_vue="COMPLET", uniquement_non_nuls=True
        )
        self.assertEqual(
            [x["id_compte"] for x in v_comp],
            ["60", "606", "60641", "60642"],
        )

        # Filtre numérique = préfixe strict (ex. "64" ne doit PAS matcher "60641")
        v_pref = construire_lignes_vue_comptes_budget(
            items_5c, lib_rac, mode_vue="5C", filtre_texte="64"
        )
        self.assertEqual([x["id_compte"] for x in v_pref], ["64321"])

    def test_lissage_enveloppes_flux_libre_et_plafonnement(self):
        """Vérifie le calcul du Flux libre (enveloppes 517xx) : zéro double comptage, TF Octobre et plafonnement."""
        import os
        import tempfile
        import core.session as session
        from modules.comptabilite.abonnements_data import creer_abonnement
        from modules.comptabilite.journal_data import (
            basculer_type_operation_ouverture,
            creer_operation_vide,
            enregistrer_mouvements_operation,
        )

        annee = session.obtenir_exercice_actif()
        for cpt, lib in (
            ("51710", "Epargne - Entretien voiture"),
            ("51770", "Epargne - Impôts"),
            ("64220", "Entretien voiture"),
            ("63520", "Taxe foncière"),
        ):
            self.inserer_compte_test(cpt, lib)

        # Fichier XML enveloppes temporaire
        xml_env = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<enveloppes_livret compte_courant="51210" seuil_alerte="100">\n'
            '  <enveloppe compte="51710" charges="64220" libelle="Entretien voiture" actif="1" />\n'
            '  <enveloppe compte="51770" charges="63520" libelle="Impôts &amp; taxes" actif="1" />\n'
            '</enveloppes_livret>\n'
        )
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as tmp:
            tmp.write(xml_env)
            chemin_env = tmp.name

        try:
            # AN sur 51770 : 658.00 € (nov. + déc. N-1)
            ok_op, _, id_an = creer_operation_vide(annee, f"01/01/{annee}", "AN Enveloppe TF")
            self.assertTrue(ok_op)
            ok_mvt, msg_mvt = enregistrer_mouvements_operation(
                id_an,
                [
                    ("51770", 658.0, 0.0),
                    ("10100", 0.0, 658.0),
                ],
            )
            self.assertTrue(ok_mvt, msg_mvt)
            ok_an, msg_an = basculer_type_operation_ouverture(id_an)
            self.assertTrue(ok_an, msg_an)

            # Abonnement mensuel multi-lignes : 51710 = 80 € + 51770 = 329 €
            ok_abo, msg_abo, _ = creer_abonnement(
                libelle="EPARGNE CHARGES FUTURES",
                date_debut=f"01/01/{annee}",
                date_fin=None,
                jour_prelevement=5,
                montant=409.0,
                compte_debit="51710",
                compte_credit="51210",
                annee=annee,
                lignes=[
                    {"id_compte": "51710", "debit": 80.0, "credit": 0.0},
                    {"id_compte": "51770", "debit": 329.0, "credit": 0.0},
                    {"id_compte": "51210", "debit": 0.0, "credit": 409.0},
                ],
            )
            self.assertTrue(ok_abo, msg_abo)

            # Budget mensuel : salaire 2 000 €, voiture 80 €/mois (déjà lissé), TF 3 900 € en Octobre uniquement
            for m in range(1, 13):
                definir_montant_budget(annee, m, "produits_encaissables", "70100", 2000.0)
                definir_montant_budget(annee, m, "charges_decaissables", "64220", 80.0)
            definir_montant_budget(annee, 10, "charges_decaissables", "63520", 3900.0)

            synth = calculer_synthese_12_mois(annee, chemin_enveloppes_xml=chemin_env)
            self.assertTrue(synth["enveloppes_actives"])
            self.assertEqual(synth["alertes_sous_provision"], [])

            # Janvier : voiture 80-80 = 0 (zéro double comptage), TF -329 -> flux libre = 1920 - 329 = 1591 €
            jan = synth["mois"][0]
            self.assertEqual(jan["flux_prevu"], Decimal("1920.00"))
            self.assertEqual(jan["ajustement_enveloppes"], Decimal("-329.00"))
            self.assertEqual(jan["flux_libre"], Decimal("1591.00"))
            self.assertEqual(jan["treso_env_fin_mois"], Decimal("987.00"))  # 658 + 329
            self.assertEqual(
                jan["treso_courant_fin_mois"] + jan["treso_env_fin_mois"],
                jan["treso_fin_mois"],
            )

            # Octobre : flux prévu = 2000 - 80 - 3900 = -1980 € ; reprise 3900 - dotation 329 = +3571 € -> flux libre = +1591 €
            octo = synth["mois"][9]
            self.assertEqual(octo["flux_prevu"], Decimal("-1980.00"))
            self.assertEqual(octo["ajustement_enveloppes"], Decimal("3571.00"))
            self.assertEqual(octo["flux_libre"], Decimal("1591.00"))
            self.assertEqual(octo["manque_enveloppes"], Decimal("0.00"))
            self.assertEqual(octo["treso_env_fin_mois"], Decimal("48.00"))  # 658 + 10*329 - 3900
            self.assertEqual(
                octo["treso_courant_fin_mois"] + octo["treso_env_fin_mois"],
                octo["treso_fin_mois"],
            )
            self.assertEqual(
                synth["treso_courant_finale"] + synth["treso_env_finale"],
                synth["treso_finale_prevue"],
            )

            # Cas sous-provisionnement : TF monte à 4 500 € en Octobre (solde dispo = 658 + 10*329 = 3 948 € -> manque 552 €)
            definir_montant_budget(annee, 10, "charges_decaissables", "63520", 4500.0)
            synth2 = calculer_synthese_12_mois(annee, chemin_enveloppes_xml=chemin_env)
            octo2 = synth2["mois"][9]
            self.assertEqual(octo2["manque_enveloppes"], Decimal("552.00"))
            self.assertEqual(octo2["ajustement_enveloppes"], Decimal("3619.00"))  # 3948 - 329
            self.assertEqual(octo2["flux_libre"], Decimal("1039.00"))  # 1591 - 552
            self.assertEqual(len(synth2["alertes_sous_provision"]), 1)
            self.assertEqual(synth2["alertes_sous_provision"][0]["compte"], "51770")
            self.assertEqual(synth2["alertes_sous_provision"][0]["manque"], Decimal("552.00"))
        finally:
            if os.path.exists(chemin_env):
                os.unlink(chemin_env)
