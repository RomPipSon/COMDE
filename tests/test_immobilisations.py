import os

import core.bdd as bdd
import core.session as session
from modules.comptabilite.immobilisations_data import (
    basculer_statut_anterieur_ligne,
    calculer_plan_amortissement_pcg,
    charger_mapping_amortissements,
    comptabiliser_amortissements_exercice,
    comptabiliser_sortie_immos_amorties,
    controler_concordance_actif,
    creer_immobilisation,
    executer_sortie_immobilisation,
    extraire_acquisitions_immo_operation,
    lister_immobilisations,
    lister_plan_amortissement,
    mettre_a_jour_plan_amortissement,
    modifier_immobilisation,
    obtenir_immobilisation,
    preparer_ecriture_amortissements_exercice,
    preparer_ecriture_sortie_immos_amorties,
    preparer_sortie_immobilisation,
    recalculer_plan_pcg_immobilisation,
    supprimer_immobilisation,
)
from modules.comptabilite.journal_data import (
    basculer_type_operation_ouverture,
    creer_operation_vide,
    enregistrer_mouvements_operation,
    supprimer_operation_et_mouvements,
)
from modules.exercices.cloture_data import (
    executer_cloture_definitive,
    simuler_cloture_exercice,
)
from modules.exercices.exercice_data import initialiser_nouvel_exercice_contexte
from modules.plan_comptable.comptes_data import inserer_nouveau_compte
from tests.base_test import BaseComptaTestCase


class TestImmobilisationsEtAmortissements(BaseComptaTestCase):
    """Tests unitaires et d'intégration de la Gestion de l'actif (Immobilisations corporelles)."""

    def _preparer_plan_immo(self, annee: int = 2026):
        """Insère les comptes 21xxx, 28xxx, 68100 et capitaux nécessaires aux tests."""
        self.inserer_compte_test("1", "CAPITAUX", annee=annee, sens_naturel="C")
        self.inserer_compte_test("12", "RÉSULTAT", annee=annee, sens_naturel="C")
        self.inserer_compte_test("12000", "Résultat bénéfice", annee=annee, sens_naturel="C")
        self.inserer_compte_test("12900", "Résultat perte", annee=annee, sens_naturel="D")
        self.inserer_compte_test("2", "IMMOBILISATION", annee=annee, sens_naturel="D")
        self.inserer_compte_test("21", "IMMOBILISATIONS CORPORELLES", annee=annee, sens_naturel="D")
        self.inserer_compte_test("21300", "Constructions", annee=annee, sens_naturel="D")
        self.inserer_compte_test("21500", "Matériel et outillage", annee=annee, sens_naturel="D")
        self.inserer_compte_test("21820", "Véhicules", annee=annee, sens_naturel="D")
        self.inserer_compte_test("21830", "Matériel Hitech", annee=annee, sens_naturel="D")
        self.inserer_compte_test("28", "AMORTISSEMENTS", annee=annee, sens_naturel="C")
        self.inserer_compte_test("28130", "Amortissement constructions", annee=annee, sens_naturel="C")
        self.inserer_compte_test("28150", "Amortissement matériel et outillage", annee=annee, sens_naturel="C")
        self.inserer_compte_test("28182", "Amortissement véhicules", annee=annee, sens_naturel="C")
        self.inserer_compte_test("28183", "Amortissement matériel Hitech", annee=annee, sens_naturel="C")
        self.inserer_compte_test("6", "CHARGES", annee=annee, sens_naturel="D")
        self.inserer_compte_test("67", "CHARGES EXCEPTIONNELLES", annee=annee, sens_naturel="D")
        self.inserer_compte_test("675", "VNC IMMOS", annee=annee, sens_naturel="D")
        self.inserer_compte_test("67500", "Valeur comptable immo corporelles cédées", annee=annee, sens_naturel="D")
        self.inserer_compte_test("68", "DOTATIONS", annee=annee, sens_naturel="D")
        self.inserer_compte_test("68100", "Dotations amortissements immo corp.", annee=annee, sens_naturel="D")

    def test_config_xml_mapping_reel_complet_et_documente(self):
        """Vérifie le fichier réel config/mapping_amortissements.xml et ses 6 associations par défaut."""
        chemin_reel = self._orig_mapping_amort_xml
        self.assertTrue(os.path.exists(chemin_reel))

        with open(chemin_reel, "r", encoding="utf-8") as f:
            contenu = f.read()
        self.assertIn("GUIDE DE PERSONNALISATION DES BALISES XML", contenu)
        self.assertIn("<mapping_amortissements", contenu)

        cfg = charger_mapping_amortissements(xml_path=chemin_reel)
        self.assertEqual(cfg["compte_dotation_defaut"], "68100")
        attendus = {
            "21300": "28130",
            "21500": "28150",
            "21820": "28182",
            "21830": "28183",
            "21840": "28184",
            "21850": "28185",
        }
        for c_immo, c_amort in attendus.items():
            self.assertIn(c_immo, cfg["associations"])
            self.assertEqual(cfg["associations"][c_immo]["compte_amort"], c_amort)
            self.assertEqual(cfg["associations"][c_immo]["compte_dotation"], "68100")

    def test_creation_compte_21_cree_compte_28_et_gere_collision_option_3b(self):
        """Créer un 21xxx crée son 28xxx et complète le XML (avec numéro distinct en cas de collision)."""
        self._preparer_plan_immo(2026)

        # 1. Cas nominal : 21860 -> 28186
        ok, msg = inserer_nouveau_compte("21860", "", "Matériel de jardin")
        self.assertTrue(ok, msg)
        self.assertIn("28186", msg)

        conn = bdd.get_connection()
        try:
            row_28 = conn.execute(
                "SELECT * FROM plan_de_comptes WHERE id_compte = '28186' AND annee = 2026;"
            ).fetchone()
            self.assertIsNotNone(row_28)
            self.assertEqual(row_28["sens_naturel"], "C")
            self.assertEqual(row_28["compte_parent"], "28")
        finally:
            conn.close()

        cfg = charger_mapping_amortissements()
        self.assertEqual(cfg["associations"]["21860"]["compte_amort"], "28186")

        # 2. Cas collision Option 3b : 21821 (28182 déjà pris par 21820) -> 28xxx libre distinct
        ok2, msg2 = inserer_nouveau_compte("21821", "", "Moto")
        self.assertTrue(ok2, msg2)
        cfg2 = charger_mapping_amortissements()
        c_amort_moto = cfg2["associations"]["21821"]["compte_amort"]
        self.assertTrue(c_amort_moto.startswith("28"))
        self.assertEqual(len(c_amort_moto), 5)
        self.assertNotEqual(c_amort_moto, "28182")
        self.assertEqual(cfg2["associations"]["21820"]["compte_amort"], "28182")

        # Vérifie que l'en-tête documentaire XML a bien été préservé lors de la réécriture
        with open(bdd.MAPPING_AMORTISSEMENTS_XML, "r", encoding="utf-8") as f:
            self.assertIn("GUIDE DE PERSONNALISATION DES BALISES XML", f.read())

    def test_calcul_plan_pcg_prorata_360j_et_arrondis_exact(self):
        """Vérifie le calcul PCG (année pleine, prorata 360j et équilibre exact en Decimal)."""
        # 1er janvier : 3 années pleines avec arrondi sur la dernière ligne
        plan_plein = calculer_plan_amortissement_pcg(1000.0, 3, "01/01/2026")
        self.assertEqual(len(plan_plein), 3)
        self.assertEqual(
            [l["montant_annuite"] for l in plan_plein], [333.33, 333.33, 333.34]
        )
        self.assertAlmostEqual(sum(l["montant_annuite"] for l in plan_plein), 1000.0, places=2)
        self.assertEqual(plan_plein[-1]["vnc_fin"], 0.0)

        # 1er juillet (180/360 = 50 %) sur 3 ans -> 4 lignes (200, 400, 400, 200)
        plan_mi = calculer_plan_amortissement_pcg(1200.0, 3, "01/07/2026")
        self.assertEqual(len(plan_mi), 4)
        self.assertEqual(
            [l["annee_exercice"] for l in plan_mi], [2026, 2027, 2028, 2029]
        )
        self.assertEqual(
            [l["montant_annuite"] for l in plan_mi], [200.0, 400.0, 400.0, 200.0]
        )
        self.assertEqual(plan_mi[-1]["vnc_fin"], 0.0)

        # Date quelconque (16/03/2026) : somme exacte == 1500.00 €
        plan_mars = calculer_plan_amortissement_pcg(1500.0, 5, "16/03/2026")
        self.assertEqual(len(plan_mars), 6)
        self.assertAlmostEqual(sum(l["montant_annuite"] for l in plan_mars), 1500.0, places=2)
        self.assertEqual(plan_mars[-1]["vnc_fin"], 0.0)

    def test_edition_manuelle_plan_et_controle_somme_egale_valeur(self):
        """Vérifie le contrôle bloquant Somme(amortissements) == Valeur d'origine."""
        ok, _, id_immo = creer_immobilisation(
            "Ordinateur portable", "21830", "01/01/2026", 1200.0, 3
        )
        self.assertTrue(ok)

        # Tentative déséquilibrée -> refusée
        ok_bad, msg_bad = mettre_a_jour_plan_amortissement(
            id_immo, {2026: 500.0, 2027: 400.0, 2028: 400.0}
        )
        self.assertFalse(ok_bad)
        self.assertIn("Contrôle échoué", msg_bad)

        # Tentative négative -> refusée
        ok_neg, _ = mettre_a_jour_plan_amortissement(
            id_immo, {2026: -100.0, 2027: 700.0, 2028: 600.0}
        )
        self.assertFalse(ok_neg)

        # Répartition manuelle équilibrée -> acceptée et VNC recalculée
        ok_good, _ = mettre_a_jour_plan_amortissement(
            id_immo, {2026: 600.0, 2027: 400.0, 2028: 200.0}
        )
        self.assertTrue(ok_good)

        plan = lister_plan_amortissement(id_immo)
        self.assertEqual([l["montant_annuite"] for l in plan], [600.0, 400.0, 200.0])
        self.assertEqual([l["amort_cumule"] for l in plan], [600.0, 1000.0, 1200.0])
        self.assertEqual([l["vnc_fin"] for l in plan], [600.0, 200.0, 0.0])
        self.assertTrue(any(l["est_manuel"] == 1 for l in plan))

        # Recalcul PCG remet 400 / 400 / 400
        ok_rec, _ = recalculer_plan_pcg_immobilisation(id_immo)
        self.assertTrue(ok_rec)
        plan2 = lister_plan_amortissement(id_immo)
        self.assertEqual([l["montant_annuite"] for l in plan2], [400.0, 400.0, 400.0])

        # Bascule ANTERIEUR sur 2026 -> exclut 2026 de la comptabilisation
        ok_ant, _ = basculer_statut_anterieur_ligne(plan2[0]["id_ligne"])
        self.assertTrue(ok_ant)
        prep = preparer_ecriture_amortissements_exercice(2026)
        self.assertFalse(prep["a_comptabiliser"])

        # Suppression autorisée tant que rien n'est comptabilisé
        ok_sup, _ = supprimer_immobilisation(id_immo)
        self.assertTrue(ok_sup)
        self.assertEqual(len(lister_immobilisations()), 0)

    def test_ecriture_cloture_regroupee_par_28xxx_idempotence_et_cloture_complete(self):
        """Vérifie le regroupement par 28xxx, le passage en COURANTE, l'annulation et la clôture."""
        self._preparer_plan_immo(2026)
        ok_init, msg_init = initialiser_nouvel_exercice_contexte(2027, 2026)
        self.assertTrue(ok_init, msg_init)

        # 2 biens sur 21830 (-> 28183) + 1 bien sur 21820 (-> 28182)
        _, _, id_pc1 = creer_immobilisation("PC Bureau", "21830", "01/01/2026", 1200.0, 3)  # 400
        _, _, id_pc2 = creer_immobilisation("Écran 4K", "21830", "01/07/2026", 600.0, 3)    # 100
        _, _, id_voiture = creer_immobilisation("Voiture", "21820", "01/01/2026", 10000.0, 5)  # 2000

        prep = preparer_ecriture_amortissements_exercice(2026)
        self.assertTrue(prep["a_comptabiliser"])
        self.assertEqual(prep["date_op"], "31/12/2026")
        self.assertEqual(prep["total_dotation"], 2500.0)
        self.assertEqual(prep["comptes_manquants"], [])

        # Vérifie le regroupement : 1 ligne Débit 68100 (2500), 2 lignes Crédit (28182: 2000, 28183: 500)
        lignes = {l["id_compte"]: (l["debit"], l["credit"]) for l in prep["lignes_ecriture"]}
        self.assertEqual(
            lignes,
            {
                "68100": (2500.0, 0.0),
                "28182": (0.0, 2000.0),
                "28183": (0.0, 500.0),
            },
        )

        # Comptabilisation
        ok, msg, id_op = comptabiliser_amortissements_exercice(2026)
        self.assertTrue(ok, msg)
        self.assertIsNotNone(id_op)

        # Idempotence : plus rien à comptabiliser sur 2026
        prep2 = preparer_ecriture_amortissements_exercice(2026)
        self.assertFalse(prep2["a_comptabiliser"])
        self.assertEqual(prep2["deja_comptabilisees"], 3)

        # Verrouillage d'une annuité déjà comptabilisée
        ok_edit, _ = mettre_a_jour_plan_amortissement(
            id_pc1, {2026: 500.0, 2027: 400.0, 2028: 300.0}
        )
        self.assertFalse(ok_edit)

        # Suppression de l'immo interdite car annuité comptabilisée
        ok_del, _ = supprimer_immobilisation(id_pc1)
        self.assertFalse(ok_del)

        # Modification du libellé autorisée même si comptabilisée, mais pas du montant
        ok_mod_lib, _ = modifier_immobilisation(
            id_pc1, "PC Bureau Pro", "21830", "01/01/2026", 1200.0, 3, "Note"
        )
        self.assertTrue(ok_mod_lib)
        ok_mod_val, _ = modifier_immobilisation(
            id_pc1, "PC Bureau Pro", "21830", "01/01/2026", 1500.0, 3
        )
        self.assertFalse(ok_mod_val)

        # Suppression de la pièce au journal -> les 3 annuités repassent en A_COMPTABILISER
        ok_sup_op, _ = supprimer_operation_et_mouvements(id_op)
        self.assertTrue(ok_sup_op)
        prep3 = preparer_ecriture_amortissements_exercice(2026)
        self.assertTrue(prep3["a_comptabiliser"])
        self.assertEqual(prep3["total_dotation"], 2500.0)

        # Re-comptabilisation puis clôture complète de 2026 -> vérifie résultat & À-Nouveaux 2027
        ok_re, _, _ = comptabiliser_amortissements_exercice(2026)
        self.assertTrue(ok_re)

        sim = simuler_cloture_exercice(2026)
        self.assertEqual(sim["total_charges"], 2500.0)
        self.assertEqual(sim["resultat_net"], -2500.0)

        ok_clo, msg_clo = executer_cloture_definitive(2026, reporter_budget=False)
        self.assertTrue(ok_clo, msg_clo)

        # Vérifie que les 28182 et 28183 sont bien reportés en À-Nouveaux sur 2027
        conn = bdd.get_connection()
        try:
            an_rows = conn.execute(
                """
                SELECT m.id_compte, m.debit, m.credit
                FROM mouvements m
                INNER JOIN operations o ON m.id_op = o.id_op
                WHERE o.annee = 2027 AND o.type_op = 'OUVERTURE';
                """
            ).fetchall()
            an_map = {r["id_compte"]: (r["debit"], r["credit"]) for r in an_rows}
            self.assertEqual(an_map["28182"], (0.0, 2000.0))
            self.assertEqual(an_map["28183"], (0.0, 500.0))
        finally:
            conn.close()

    def test_annees_anterieures_ouverture_compta_jamais_comptabilisees(self):
        """Les annuités antérieures au 1er exercice de la compta passent automatiquement en ANTERIEUR."""
        # La base de test commence en 2026 (MIN(exercices.annee) == 2026)
        ok, msg, id_tv = creer_immobilisation(
            "Télévision ancienne", "21830", "01/01/2024", 500.0, 5
        )
        self.assertTrue(ok, msg)

        plan = lister_plan_amortissement(id_tv)
        statuts = {l["annee_exercice"]: l["statut"] for l in plan}
        self.assertEqual(statuts[2024], "ANTERIEUR")
        self.assertEqual(statuts[2025], "ANTERIEUR")
        self.assertEqual(statuts[2026], "A_COMPTABILISER")
        self.assertEqual(statuts[2027], "A_COMPTABILISER")
        self.assertEqual(statuts[2028], "A_COMPTABILISER")

        # Impossible de repasser 2024 en A_COMPTABILISER
        ligne_2024 = next(l for l in plan if l["annee_exercice"] == 2024)
        ok_basc, _ = basculer_statut_anterieur_ligne(ligne_2024["id_ligne"])
        self.assertFalse(ok_basc)

        # Préparation pour 2024 ou 2025 ne doit rien proposer ; 2026 ne propose que 100 €
        self.assertFalse(preparer_ecriture_amortissements_exercice(2024)["a_comptabiliser"])
        self.assertFalse(preparer_ecriture_amortissements_exercice(2025)["a_comptabiliser"])
        prep_2026 = preparer_ecriture_amortissements_exercice(2026)
        self.assertTrue(prep_2026["a_comptabiliser"])
        self.assertEqual(prep_2026["total_dotation"], 100.0)

    def test_sortie_cloture_immo_totalement_amortie(self):
        """Une immo atteignant VNC = 0 € est proposée en sortie (Débit 28xxx / Crédit 21xxx) à la clôture."""
        self._preparer_plan_immo(2026)
        _, _, id_immo = creer_immobilisation(
            "Imprimante", "21830", "01/01/2026", 500.0, 1
        )
        ok_dot, _, _ = comptabiliser_amortissements_exercice(2026)
        self.assertTrue(ok_dot)

        immo = obtenir_immobilisation(id_immo)
        self.assertEqual(immo["statut"], "AMORTI")

        prep = preparer_ecriture_sortie_immos_amorties(2026)
        self.assertTrue(prep["a_sortir"])
        self.assertEqual(prep["total_sortie"], 500.0)
        lignes = {l["id_compte"]: (l["debit"], l["credit"]) for l in prep["lignes_ecriture"]}
        self.assertEqual(lignes, {"28183": (500.0, 0.0), "21830": (0.0, 500.0)})

        ok_s, msg_s, id_op_s = comptabiliser_sortie_immos_amorties(2026)
        self.assertTrue(ok_s, msg_s)
        self.assertIsNotNone(id_op_s)

        immo2 = obtenir_immobilisation(id_immo)
        self.assertEqual(immo2["statut"], "SORTI")
        self.assertEqual(immo2["motif_sortie"], "FIN_AMORTISSEMENT")
        self.assertEqual(immo2["vnc_sortie"], 0.0)

        # Idempotence : plus rien à sortir
        self.assertFalse(preparer_ecriture_sortie_immos_amorties(2026)["a_sortir"])

    def test_sortie_en_cours_dannee_prorata_vnc_67500_et_annulation(self):
        """Sortie en cours d'année : prorata 360j, sortie 28xxx + 67500 / 21xxx, purge futur & annulation."""
        self._preparer_plan_immo(2026)
        _, _, id_immo = creer_immobilisation(
            "PC Portable", "21830", "01/01/2026", 1200.0, 3
        )

        # Sortie au 30/06/2026 -> 180/360 = 50 % de 400 € = 200 € ; VNC = 1000 €
        ok_p, msg_p, prep = preparer_sortie_immobilisation(id_immo, "30/06/2026", "CESSION")
        self.assertTrue(ok_p, msg_p)
        self.assertEqual(prep["dotation_complementaire"], 200.0)
        self.assertEqual(prep["amort_cumule_final"], 200.0)
        self.assertEqual(prep["vnc_residuelle"], 1000.0)

        lignes_s = {l["id_compte"]: (l["debit"], l["credit"]) for l in prep["lignes_sortie"]}
        self.assertEqual(
            lignes_s,
            {
                "28183": (200.0, 0.0),
                "67500": (1000.0, 0.0),
                "21830": (0.0, 1200.0),
            },
        )

        ok_e, msg_e, res = executer_sortie_immobilisation(id_immo, "30/06/2026", "CESSION")
        self.assertTrue(ok_e, msg_e)
        self.assertIsNotNone(res["id_op_dotation"])
        self.assertIsNotNone(res["id_op_sortie"])

        immo = obtenir_immobilisation(id_immo)
        self.assertEqual(immo["statut"], "SORTI")
        self.assertEqual(immo["date_sortie"], "30/06/2026")
        self.assertEqual(immo["motif_sortie"], "CESSION")
        self.assertEqual(immo["vnc_sortie"], 1000.0)

        # Les annuités futures (2027, 2028) ont été passées en ANNULE (conservées pour réversibilité)
        plan = lister_plan_amortissement(id_immo)
        statuts_plan = {l["annee_exercice"]: l["statut"] for l in plan}
        self.assertEqual(
            statuts_plan,
            {2026: "COMPTABILISE", 2027: "ANNULE", 2028: "ANNULE"},
        )
        self.assertEqual(plan[0]["montant_annuite"], 200.0)

        # Aucune dotation supplémentaire ne doit être proposée à la clôture 2026
        self.assertFalse(preparer_ecriture_amortissements_exercice(2026)["a_comptabiliser"])

        # Suppression de la pièce de sortie au journal -> l'immo est rouverte et 2027/2028 restaurés !
        ok_sup, _ = supprimer_operation_et_mouvements(res["id_op_sortie"])
        self.assertTrue(ok_sup)
        immo_re = obtenir_immobilisation(id_immo)
        self.assertEqual(immo_re["statut"], "ACTIF")
        self.assertIsNone(immo_re["date_sortie"])
        plan_re = lister_plan_amortissement(id_immo)
        statuts_re = {l["annee_exercice"]: l["statut"] for l in plan_re}
        self.assertEqual(
            statuts_re,
            {2026: "COMPTABILISE", 2027: "A_COMPTABILISER", 2028: "A_COMPTABILISER"},
        )

    def test_bien_non_amortissable_concordance_actif_et_detection_journal(self):
        """Teste durée=0 (non amortissable), concordance IMO<->Balance et détection Journal 21xxx."""
        self._preparer_plan_immo(2026)
        self.inserer_compte_test("5", "FINANCIERS", annee=2026, sens_naturel="D")
        self.inserer_compte_test("51200", "Banque", annee=2026, sens_naturel="D")

        # 1. Saisie au Journal d'un achat d'un bien non amortissable (ex. 21300 Construction/Terrain)
        ok_op, _, id_op_achat = creer_operation_vide(2026, "15/02/2026", "Achat terrain")
        self.assertTrue(ok_op)
        ok_mvt, _ = enregistrer_mouvements_operation(
            id_op_achat,
            [["21300", 5000.0, 0.0, "", None], ["51200", 0.0, 5000.0, "", None]],
        )
        self.assertTrue(ok_mvt)

        # Détection automatique de l'acquisition sur pièce COURANTE
        acqs = extraire_acquisitions_immo_operation(id_op_achat)
        self.assertEqual(len(acqs), 1)
        self.assertEqual(acqs[0]["id_compte_immo"], "21300")
        self.assertEqual(acqs[0]["valeur_origine"], 5000.0)

        # Création de la fiche non amortissable (durée = 0) liée à id_op_achat
        ok_im, msg_im, id_terr = creer_immobilisation(
            "Terrain",
            "21300",
            "15/02/2026",
            5000.0,
            0,
            id_op_acquisition=id_op_achat,
        )
        self.assertTrue(ok_im, msg_im)
        self.assertEqual(lister_plan_amortissement(id_terr), [])
        self.assertEqual(obtenir_immobilisation(id_terr)["statut"], "ACTIF")

        # Une fois liée, l'opération n'est plus re-détectée en doublon
        self.assertEqual(extraire_acquisitions_immo_operation(id_op_achat), [])

        # Une pièce OUVERTURE [AN] sur 21xxx ne déclenche pas la détection d'achat courant
        ok_an, _, id_op_an = creer_operation_vide(2026, "01/01/2026", "Bilan ouverture")
        self.assertTrue(ok_an)
        enregistrer_mouvements_operation(
            id_op_an,
            [["21830", 1000.0, 0.0, "", None], ["51200", 0.0, 1000.0, "", None]],
        )
        basculer_type_operation_ouverture(id_op_an)
        self.assertEqual(extraire_acquisitions_immo_operation(id_op_an), [])

        # Concordance avant saisie du bien 21830 dans IMO -> écart détecté sur 21830
        rap_ecart = controler_concordance_actif(2026)
        self.assertFalse(rap_ecart["est_conforme_global"])
        self.assertEqual(rap_ecart["ecart_21"], -1000.0)

        # Ajout du bien 21830 dans IMO -> concordance parfaite (0,00 €) !
        creer_immobilisation("PC", "21830", "01/01/2026", 1000.0, 4)
        rap_ok = controler_concordance_actif(2026)
        self.assertTrue(rap_ok["est_conforme_global"])
        self.assertEqual(rap_ok["total_imo_21"], 6000.0)
        self.assertEqual(rap_ok["total_compta_21"], 6000.0)
        self.assertEqual(rap_ok["ecart_21"], 0.0)

        # Le bien non amortissable (durée = 0) n'est jamais doté ni sorti auto à la clôture
        prep_dot = preparer_ecriture_amortissements_exercice(2026)
        self.assertEqual(prep_dot["total_dotation"], 250.0)  # uniquement le PC (1000/4)

        # Sortie manuelle du bien non amortissable -> 100 % en 67500 / 21300
        ok_s, msg_s, res_s = executer_sortie_immobilisation(id_terr, "20/11/2026", "CESSION")
        self.assertTrue(ok_s, msg_s)
        self.assertIsNone(res_s["id_op_dotation"])
        self.assertIsNotNone(res_s["id_op_sortie"])
        self.assertEqual(obtenir_immobilisation(id_terr)["vnc_sortie"], 5000.0)

    def test_tris_multi_criteres_immobilisations(self):
        """Vérifie les 7 critères de tri (ascendant et descendant) de l'écran IMO."""
        from ui.comptabilite_ui.immobilisations_ui import trier_immobilisations

        jeu = [
            {
                "id_immo": 2,
                "id_compte_immo": "21840",
                "date_acquisition": "01/07/2024",
                "valeur_origine": 300.0,
                "vnc_actuelle": 150.0,
                "statut": "SORTI",
                "libelle": "Canapé",
            },
            {
                "id_immo": 1,
                "id_compte_immo": "21830",
                "date_acquisition": "15/01/2026",
                "valeur_origine": 1200.0,
                "vnc_actuelle": 900.0,
                "statut": "ACTIF",
                "libelle": "Téléviseur",
            },
            {
                "id_immo": 3,
                "id_compte_immo": "21300",
                "date_acquisition": "01/03/2025",
                "valeur_origine": 500.0,
                "vnc_actuelle": 0.0,
                "statut": "AMORTI",
                "libelle": "Abri jardin",
            },
        ]

        self.assertEqual([x["id_immo"] for x in trier_immobilisations(jeu, "id", False)], [1, 2, 3])
        self.assertEqual([x["id_immo"] for x in trier_immobilisations(jeu, "id", True)], [3, 2, 1])
        self.assertEqual([x["id_immo"] for x in trier_immobilisations(jeu, "compte", False)], [3, 1, 2])
        self.assertEqual([x["id_immo"] for x in trier_immobilisations(jeu, "date", True)], [1, 3, 2])
        self.assertEqual([x["id_immo"] for x in trier_immobilisations(jeu, "valeur", True)], [1, 3, 2])
        self.assertEqual([x["id_immo"] for x in trier_immobilisations(jeu, "vnc", True)], [1, 2, 3])
        self.assertEqual([x["id_immo"] for x in trier_immobilisations(jeu, "statut", False)], [1, 3, 2])
        self.assertEqual([x["id_immo"] for x in trier_immobilisations(jeu, "libelle", False)], [3, 2, 1])
