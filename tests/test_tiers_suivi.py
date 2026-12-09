import unittest

import core.bdd as bdd
import modules.analyse.controles_compta_data as controles_data
import modules.comptabilite.abonnements_data as abo_data
import modules.comptabilite.journal_data as journal_data
import modules.tiers.tiers_data as tiers_data
import modules.tiers.tiers_suivi_data as suivi_data
from tests.base_test import BaseComptaTestCase
from ui.comptabilite_ui.journal_popups import _construire_items_tiers_popup
from ui.tiers_ui.tiers_suivi_ui import _formater_comptes_resumes


class TestTiersSuiviElargi(BaseComptaTestCase):
    """Tests de non-régression pour le suivi élargi des tiers (classes 4, 6 et 7)."""

    def setUp(self):
        super().setUp()
        self.inserer_compte_test("40101", "Fournisseur EDF", annee=2026, sens_naturel="C")
        self.inserer_compte_test("40100", "Fournisseurs divers", annee=2026, sens_naturel="C")
        self.inserer_compte_test("51200", "Banque principale", annee=2026)
        self.inserer_compte_test("60610", "Électricité", annee=2026)
        self.inserer_compte_test("60630", "Alimentation", annee=2026)
        self.inserer_compte_test("70600", "Prestations / Recettes", annee=2026, sens_naturel="C")

    def _creer_ecriture(self, date_op: str, libelle: str, lignes: list) -> tuple[int, list]:
        ok_op, msg_op, id_op = journal_data.creer_operation_vide(2026, date_op, libelle)
        self.assertTrue(ok_op, msg_op)
        ok_m, msg_m = journal_data.enregistrer_mouvements_operation(id_op, lignes)
        self.assertTrue(ok_m, msg_m)
        return id_op, journal_data.obtenir_mouvements_operation(id_op)

    def test_eligibilite_comptes_classes_4_6_7(self):
        self.assertTrue(suivi_data.compte_eligible_suivi_tiers("40100"))
        self.assertTrue(suivi_data.compte_eligible_suivi_tiers("60610"))
        self.assertTrue(suivi_data.compte_eligible_suivi_tiers("70600"))
        self.assertFalse(suivi_data.compte_eligible_suivi_tiers("51200"))
        self.assertFalse(suivi_data.compte_eligible_suivi_tiers("21800"))
        self.assertFalse(suivi_data.compte_eligible_suivi_tiers("10100"))
        self.assertFalse(suivi_data.compte_eligible_suivi_tiers("606"))
        self.assertFalse(suivi_data.compte_eligible_suivi_tiers(""))

    def test_tiers_divers_garanti_et_protege(self):
        divers = suivi_data.obtenir_ou_creer_tiers_divers()
        self.assertEqual(divers["nom"], "Divers")
        self.assertEqual(divers["est_divers"], 1)

        ok_ren, _ = suivi_data.renommer_partenaire(divers["id_partenaire"], "Autre")
        self.assertFalse(ok_ren)

        ok_sup, _ = suivi_data.archiver_ou_supprimer_partenaire(divers["id_partenaire"])
        self.assertFalse(ok_sup)

        _, _, edf = suivi_data.creer_partenaire("EDF")
        ok_fus, _ = suivi_data.fusionner_partenaires(divers["id_partenaire"], edf["id_partenaire"])
        self.assertFalse(ok_fus)

    def test_suggestions_par_compte_frequence_et_preselection_cl4(self):
        ok1, _, p_carrefour = suivi_data.creer_partenaire("Carrefour")
        ok2, _, p_lidl = suivi_data.creer_partenaire("Lidl")
        ok3, _, p_sncf = suivi_data.creer_partenaire("SNCF")
        self.assertTrue(ok1 and ok2 and ok3)

        # 2 opérations Carrefour et 1 opération Lidl sur 60630
        for d in ("05/01/2026", "12/01/2026"):
            _, mvts = self._creer_ecriture(
                d,
                "Courses Carrefour",
                [["60630", 50.0, 0.0, "", None], ["51200", 0.0, 50.0, "", None]],
            )
            mvt_606 = next(m for m in mvts if m[0] == "60630")
            ok_a, _ = suivi_data.definir_partenaire_mouvement(mvt_606[4], p_carrefour["id_partenaire"])
            self.assertTrue(ok_a)

        _, mvts_l = self._creer_ecriture(
            "15/01/2026",
            "Courses Lidl",
            [["60630", 30.0, 0.0, "", None], ["51200", 0.0, 30.0, "", None]],
        )
        mvt_l = next(m for m in mvts_l if m[0] == "60630")
        suivi_data.definir_partenaire_mouvement(mvt_l[4], p_lidl["id_partenaire"])

        sugg = suivi_data.lister_suggestions_tiers_pour_compte("60630")
        self.assertIsNone(sugg["tiers_cl4_preselectionne"])
        noms_utilises = [u["nom"] for u in sugg["utilises_compte"]]
        self.assertEqual(noms_utilises, ["Carrefour", "Lidl"])
        self.assertEqual(sugg["utilises_compte"][0]["nb_utilisations"], 2)
        self.assertEqual(sugg["utilises_compte"][1]["nb_utilisations"], 1)
        noms_autres = [a["nom"] for a in sugg["autres_tiers"]]
        self.assertIn("SNCF", noms_autres)
        self.assertNotIn("Carrefour", noms_autres)
        self.assertEqual(sugg["tiers_divers"]["nom"], "Divers")

        # Compte classe 4 : aucun auto-import d'intitulé de compte dans repertoire_tiers
        ok_t, msg_t = tiers_data.creer_ou_maj_tiers("40101", "FOURNISSEUR", "Dettes Commerçants", annee=2026)
        self.assertTrue(ok_t, msg_t)
        sugg_cl4 = suivi_data.lister_suggestions_tiers_pour_compte("40101")
        self.assertIsNone(sugg_cl4["tiers_cl4_preselectionne"])
        tous_noms_cl4 = [t["nom"] for t in sugg_cl4["utilises_compte"] + sugg_cl4["autres_tiers"]]
        self.assertNotIn("Dettes Commerçants", tous_noms_cl4)

    def test_synthese_decimal_drilldown_reaffectation_et_cascade(self):
        _, _, p_edf = suivi_data.creer_partenaire("EDF")
        divers = suivi_data.obtenir_ou_creer_tiers_divers()

        id_op1, mvts1 = self._creer_ecriture(
            "10/02/2026",
            "Facture EDF février",
            [["60610", 85.40, 0.0, "", None], ["51200", 0.0, 85.40, "", None]],
        )
        mvt_ch = next(m for m in mvts1 if m[0] == "60610")
        suivi_data.definir_partenaire_mouvement(mvt_ch[4], p_edf["id_partenaire"])

        id_op2, mvts2 = self._creer_ecriture(
            "20/03/2026",
            "Remboursement EDF",
            [["51200", 15.10, 0.0, "", None], ["70600", 0.0, 15.10, "", None]],
        )
        mvt_pr = next(m for m in mvts2 if m[0] == "70600")
        suivi_data.definir_partenaire_mouvement(mvt_pr[4], p_edf["id_partenaire"])

        synthese = suivi_data.lister_synthese_partenaires(annee=2026)
        ligne_edf = next(r for r in synthese if r["id_partenaire"] == p_edf["id_partenaire"])
        self.assertEqual(ligne_edf["nb_operations"], 2)
        self.assertEqual(ligne_edf["total_charges"], 85.40)
        self.assertEqual(ligne_edf["total_produits"], 15.10)

        # Filtrage par période (uniquement février)
        synthese_fev = suivi_data.lister_synthese_partenaires(
            annee=2026, date_debut="01/02/2026", date_fin="28/02/2026"
        )
        ligne_edf_fev = next(r for r in synthese_fev if r["id_partenaire"] == p_edf["id_partenaire"])
        self.assertEqual(ligne_edf_fev["nb_operations"], 1)
        self.assertEqual(ligne_edf_fev["total_charges"], 85.40)
        self.assertEqual(ligne_edf_fev["total_produits"], 0.0)

        # Drill-down & lister_id_ops_partenaire
        mvts_edf = suivi_data.lister_mouvements_partenaire(p_edf["id_partenaire"], annee=2026)
        self.assertEqual(len(mvts_edf), 2)
        self.assertEqual(
            suivi_data.lister_id_ops_partenaire(p_edf["id_partenaire"], annee=2026),
            {id_op1, id_op2},
        )

        # Réaffectation vers Divers
        ok_reaff, _ = suivi_data.reaffecter_partenaire_mouvement(mvt_ch[4], divers["id_partenaire"])
        self.assertTrue(ok_reaff)
        part_op1 = suivi_data.obtenir_partenaires_operation(id_op1)
        self.assertEqual(part_op1[mvt_ch[4]]["nom"], "Divers")

        # Suppression de l'opération -> ON DELETE CASCADE sur mouvements_partenaires
        journal_data.supprimer_operation_et_mouvements(id_op1)
        self.assertEqual(suivi_data.obtenir_partenaires_operation(id_op1), {})

    def test_renommage_fusion_et_archivage(self):
        _, _, p1 = suivi_data.creer_partenaire("Carrefour Market")
        _, _, p2 = suivi_data.creer_partenaire("Carrefour")
        _, _, p_inutilise = suivi_data.creer_partenaire("Temporaire")

        # Renommage
        ok_r, _ = suivi_data.renommer_partenaire(p1["id_partenaire"], "Carrefour City")
        self.assertTrue(ok_r)
        self.assertEqual(suivi_data.obtenir_partenaire(p1["id_partenaire"])["nom"], "Carrefour City")

        # Affecter un mouvement à p1 et créer un abonnement lié à p1
        _, mvts = self._creer_ecriture(
            "05/04/2026",
            "Achat City",
            [["60630", 42.0, 0.0, "", None], ["51200", 0.0, 42.0, "", None]],
        )
        mvt_id = next(m[4] for m in mvts if m[0] == "60630")
        suivi_data.definir_partenaire_mouvement(mvt_id, p1["id_partenaire"])

        ok_ab, msg_ab, id_abo = abo_data.creer_abonnement(
            libelle="Panier mensuel",
            date_debut="01/01/2026",
            date_fin=None,
            jour_prelevement=5,
            montant=50.0,
            compte_debit="60630",
            compte_credit="51200",
            annee=2026,
            id_partenaire=p1["id_partenaire"],
        )
        self.assertTrue(ok_ab, msg_ab)

        # Fusion de p1 dans p2
        ok_f, msg_f = suivi_data.fusionner_partenaires(p1["id_partenaire"], p2["id_partenaire"])
        self.assertTrue(ok_f, msg_f)
        self.assertIsNone(suivi_data.obtenir_partenaire(p1["id_partenaire"]))
        mvts_p2 = suivi_data.lister_mouvements_partenaire(p2["id_partenaire"], annee=2026)
        self.assertEqual(len(mvts_p2), 1)
        abos = abo_data.lister_abonnements(annee=2026)
        abo_trouve = next(a for a in abos if a["id_abonnement"] == id_abo)
        self.assertEqual(abo_trouve["id_partenaire"], p2["id_partenaire"])
        self.assertEqual(abo_trouve["nom_partenaire"], "Carrefour")

        # Archivage (utilisé -> sommeil) vs Suppression (inutilisé -> supprimé)
        ok_s1, _ = suivi_data.archiver_ou_supprimer_partenaire(p_inutilise["id_partenaire"])
        self.assertTrue(ok_s1)
        self.assertIsNone(suivi_data.obtenir_partenaire(p_inutilise["id_partenaire"]))

        ok_s2, _ = suivi_data.archiver_ou_supprimer_partenaire(p2["id_partenaire"])
        self.assertTrue(ok_s2)
        self.assertEqual(suivi_data.obtenir_partenaire(p2["id_partenaire"])["actif"], 0)

    def test_propagation_tiers_abonnement_a_la_comptabilisation(self):
        _, _, p_edf = suivi_data.creer_partenaire("EDF")
        ok_ab, msg_ab, id_abo = abo_data.creer_abonnement(
            libelle="Mensualité EDF",
            date_debut="01/01/2026",
            date_fin="31/03/2026",
            jour_prelevement=10,
            montant=95.0,
            compte_debit="60610",
            compte_credit="51200",
            annee=2026,
            id_partenaire=p_edf["id_partenaire"],
        )
        self.assertTrue(ok_ab, msg_ab)

        echeances = abo_data.lister_echeances_abonnement(id_abo, annee=2026)
        self.assertGreaterEqual(len(echeances), 1)
        ok_c, msg_c, id_op = abo_data.comptabiliser_echeance(echeances[0]["id_echeance"])
        self.assertTrue(ok_c, msg_c)

        mvts = journal_data.obtenir_mouvements_operation(id_op)
        parts = suivi_data.obtenir_partenaires_operation(id_op)
        mvt_606 = next(m for m in mvts if m[0] == "60610")
        mvt_512 = next(m for m in mvts if m[0] == "51200")
        self.assertIn(mvt_606[4], parts)
        self.assertEqual(parts[mvt_606[4]]["nom"], "EDF")
        self.assertNotIn(mvt_512[4], parts)

    def test_construction_items_popup_multi_lignes_et_filtre(self):
        _, _, p_edf = suivi_data.creer_partenaire("EDF")
        sugg = suivi_data.lister_suggestions_tiers_pour_compte("60610")
        items = _construire_items_tiers_popup(
            sugg,
            filtre_texte="",
            tiers_precedent={"id_partenaire": p_edf["id_partenaire"], "nom": "EDF"},
            nb_restants=3,
        )
        labels = [it["label"] for it in items]
        self.assertTrue(any("Même tiers : EDF" in l for l in labels))
        self.assertTrue(any("3 lignes restantes" in l for l in labels))
        self.assertTrue(any("Divers" in l for l in labels))

        items_filtres = _construire_items_tiers_popup(sugg, filtre_texte="NouveauCommercant")
        self.assertTrue(
            any("NouveauCommercant" in it["label"] and it["type"] == "nouveau" for it in items_filtres)
        )

    def test_comptes_rattaches_ventilation_et_filtre_compte(self):
        # Créer un tiers utilisateur EDF puis l'utiliser en 40101, 60610 et 70600
        ok_p, _, p_edf = suivi_data.creer_partenaire("EDF")
        self.assertTrue(ok_p and p_edf is not None)

        _, mvts1 = self._creer_ecriture(
            "10/01/2026",
            "Facture EDF janvier",
            [["60610", 120.25, 0.0, "", None], ["40101", 0.0, 120.25, "", None]],
        )
        mvt_606 = next(m for m in mvts1 if m[0] == "60610")
        mvt_401 = next(m for m in mvts1 if m[0] == "40101")
        suivi_data.definir_partenaire_mouvement(mvt_606[4], p_edf["id_partenaire"])
        suivi_data.definir_partenaire_mouvement(mvt_401[4], p_edf["id_partenaire"])

        _, mvts2 = self._creer_ecriture(
            "15/02/2026",
            "Régularisation EDF",
            [["51200", 20.10, 0.0, "", None], ["70600", 0.0, 20.10, "", None]],
        )
        mvt_706 = next(m for m in mvts2 if m[0] == "70600")
        suivi_data.definir_partenaire_mouvement(mvt_706[4], p_edf["id_partenaire"])

        # Vérification de comptes_rattaches dans la synthèse (40101 + 60610 + 70600)
        synthese = suivi_data.lister_synthese_partenaires(annee=2026)
        ligne_edf = next(r for r in synthese if r["id_partenaire"] == p_edf["id_partenaire"])
        self.assertEqual(ligne_edf["comptes_rattaches"], ["40101", "60610", "70600"])
        self.assertEqual(_formater_comptes_resumes(ligne_edf["comptes_rattaches"]), "40101 (+2)")
        self.assertEqual(_formater_comptes_resumes(["60610", "70600"]), "60610, 70600")
        self.assertEqual(_formater_comptes_resumes(["60610"]), "60610")
        self.assertEqual(_formater_comptes_resumes([]), "—")

        # Ventilation par compte sur janvier uniquement (70600 présent par historique, 0 en période)
        ventilation_jan = suivi_data.lister_comptes_partenaire(
            p_edf["id_partenaire"],
            annee=2026,
            date_debut="01/01/2026",
            date_fin="31/01/2026",
        )
        par_cpt = {v["id_compte"]: v for v in ventilation_jan}
        self.assertEqual(set(par_cpt.keys()), {"40101", "60610", "70600"})
        self.assertEqual(par_cpt["40101"]["nb_mouvements_periode"], 1)
        self.assertEqual(par_cpt["60610"]["nb_mouvements_periode"], 1)
        self.assertEqual(par_cpt["60610"]["montant_net"], 120.25)
        self.assertEqual(par_cpt["70600"]["nb_mouvements_periode"], 0)
        self.assertEqual(par_cpt["70600"]["nb_mouvements_total"], 1)

        # Drill-down filtré par compte
        mvts_606_seul = suivi_data.lister_mouvements_partenaire(
            p_edf["id_partenaire"], annee=2026, id_compte="60610"
        )
        self.assertEqual(len(mvts_606_seul), 1)
        self.assertEqual(mvts_606_seul[0]["id_compte"], "60610")

    def test_anti_doublons_normalisation_levenshtein_filtre_et_audit(self):
        # Normalisation canonique
        self.assertEqual(suivi_data.cle_canonique_tiers("E.D.F."), "edf")
        self.assertEqual(suivi_data.cle_canonique_tiers("L'Oréal"), "loreal")
        self.assertEqual(suivi_data.cle_canonique_tiers("Éric"), "eric")

        ok1, _, p_amz = suivi_data.creer_partenaire("AMAZON")
        ok2, _, p_edf = suivi_data.creer_partenaire("EDF")
        self.assertTrue(ok1 and ok2)

        # Blocage d'un équivalent canonique exact (E.D.F. vs EDF)
        ok_dup, _, part_dup = suivi_data.creer_partenaire("E.D.F.")
        self.assertFalse(ok_dup)
        self.assertEqual(part_dup["id_partenaire"], p_edf["id_partenaire"])

        # Détection faute de frappe AMAON -> AMAZON
        similaires = suivi_data.detecter_tiers_similaires("AMAON")
        self.assertGreaterEqual(len(similaires), 1)
        self.assertEqual(similaires[0]["nom"], "AMAZON")
        self.assertGreaterEqual(similaires[0]["score"], 0.80)

        # Aucun faux positif sur un nom totalement différent
        self.assertEqual(suivi_data.detecter_tiers_similaires("Boulangerie"), [])

        # Filtrage flou dans le popup : saisir AMAON garde AMAZON visible !
        sugg = suivi_data.lister_suggestions_tiers_pour_compte("60630")
        items = _construire_items_tiers_popup(sugg, filtre_texte="AMAON")
        noms_proposes = [it["nom"] for it in items if it["type"] == "tiers"]
        self.assertIn("AMAZON", noms_proposes)

        # Audit a posteriori : si un quasi-doublon a été créé volontairement, lister_doublons_potentiels le repère
        ok3, _, p_amaon = suivi_data.creer_partenaire("AMAON")
        self.assertTrue(ok3)
        _, mvts = self._creer_ecriture(
            "10/01/2026",
            "Commande Amazon",
            [["60630", 29.99, 0.0, "", None], ["51200", 0.0, 29.99, "", None]],
        )
        mvt_606 = next(m for m in mvts if m[0] == "60630")
        suivi_data.definir_partenaire_mouvement(mvt_606[4], p_amz["id_partenaire"])

        paires = suivi_data.lister_doublons_potentiels()
        self.assertEqual(len(paires), 1)
        self.assertEqual(paires[0]["source"]["nom"], "AMAON")
        self.assertEqual(paires[0]["cible"]["nom"], "AMAZON")

    def test_securisation_imputations_coherence_correction_et_controles(self):
        _, _, p_edf = suivi_data.creer_partenaire("EDF")
        divers = suivi_data.obtenir_ou_creer_tiers_divers()

        # 1er mouvement EDF -> pas d'alerte
        self.assertIsNone(
            suivi_data.verifier_coherence_compte_tiers(p_edf["id_partenaire"], "60610", annee=2026)
        )

        # 3 factures EDF sur 60610
        for d in ("05/01/2026", "05/02/2026", "05/03/2026"):
            _, mvts = self._creer_ecriture(
                d,
                "Facture EDF",
                [["60610", 80.0, 0.0, "", None], ["51200", 0.0, 80.0, "", None]],
            )
            mvt_606 = next(m for m in mvts if m[0] == "60610")
            suivi_data.definir_partenaire_mouvement(mvt_606[4], p_edf["id_partenaire"])

        # Comptes habituels : 60610 (3x)
        hab = suivi_data.lister_comptes_habituels_partenaire(p_edf["id_partenaire"], annee=2026)
        self.assertEqual(len(hab), 1)
        self.assertEqual(hab[0]["id_compte"], "60610")
        self.assertEqual(hab[0]["nb_utilisations"], 3)

        # EDF sur 60610 -> OK ; Divers sur 60630 -> OK ; EDF sur 60630 -> ALERTE !
        self.assertIsNone(
            suivi_data.verifier_coherence_compte_tiers(p_edf["id_partenaire"], "60610", annee=2026)
        )
        self.assertIsNone(
            suivi_data.verifier_coherence_compte_tiers(divers["id_partenaire"], "60630", annee=2026)
        )
        alerte = suivi_data.verifier_coherence_compte_tiers(
            p_edf["id_partenaire"], "60630", annee=2026
        )
        self.assertIsNotNone(alerte)
        self.assertEqual(alerte["nom_tiers"], "EDF")
        self.assertEqual(alerte["comptes_habituels"][0]["id_compte"], "60610")

        # Création d'une écriture isolée EDF sur 60630 + 1 écriture sans tiers
        id_op_atyp, mvts_atyp = self._creer_ecriture(
            "10/04/2026",
            "Erreur compte EDF",
            [["60630", 45.0, 0.0, "", None], ["51200", 0.0, 45.0, "", None]],
        )
        mvt_atyp = next(m for m in mvts_atyp if m[0] == "60630")
        suivi_data.definir_partenaire_mouvement(mvt_atyp[4], p_edf["id_partenaire"])

        self._creer_ecriture(
            "12/04/2026",
            "Dépense sans tiers",
            [["60630", 12.0, 0.0, "", None], ["51200", 0.0, 12.0, "", None]],
        )

        # Contrôle imputations_tiers_atypiques -> détecte l'écriture sur 60630
        alertes_atyp = controles_data.executer_controles_comptables(
            annee=2026,
            config_controles=[{"id": "imputations_tiers_atypiques", "actif": True, "params": {"min_habituels": "3"}}],
        )
        self.assertEqual(len(alertes_atyp), 1)
        self.assertEqual(alertes_atyp[0]["compte"], "60630")

        # Contrôle mouvements_sans_tiers -> détecte le mouvement sans tiers
        alertes_sans = controles_data.executer_controles_comptables(
            annee=2026,
            config_controles=[{"id": "mouvements_sans_tiers", "actif": True, "params": {}}],
        )
        self.assertEqual(len(alertes_sans), 1)
        self.assertEqual(alertes_sans[0]["severite"], "INFO")

        # Correction directe du compte vers 60610 -> fait disparaître l'alerte atypique !
        ok_corr, msg_corr = suivi_data.corriger_compte_mouvement(mvt_atyp[4], "60610")
        self.assertTrue(ok_corr, msg_corr)
        mvts_verif = journal_data.obtenir_mouvements_operation(id_op_atyp)
        self.assertTrue(any(m[0] == "60610" for m in mvts_verif))

        alertes_apres = controles_data.executer_controles_comptables(
            annee=2026,
            config_controles=[{"id": "imputations_tiers_atypiques", "actif": True, "params": {"min_habituels": "3"}}],
        )
        self.assertEqual(alertes_apres, [])

    def test_suggestions_tiers_par_libelle_apprentissage_et_signal_direct(self):
        _, _, p_carrefour = suivi_data.creer_partenaire("Carrefour")
        _, _, p_alan = suivi_data.creer_partenaire("ALAN")
        _, _, p_sncf = suivi_data.creer_partenaire("SNCF")

        # 3 écritures historiques « Courses alimentaires supermarché » associées à Carrefour
        for d in ("10/01/2026", "10/02/2026", "10/03/2026"):
            _, mvts = self._creer_ecriture(
                d,
                "Courses alimentaires supermarché",
                [["60630", 85.0, 0.0, "", None], ["51200", 0.0, 85.0, "", None]],
            )
            mvt_606 = next(m for m in mvts if m[0] == "60630")
            suivi_data.definir_partenaire_mouvement(mvt_606[4], p_carrefour["id_partenaire"])

        # Apprentissage : « Courses alimentaire » (même au singulier) remonte Carrefour en #1
        sugg_courses = suivi_data.lister_suggestions_tiers_pour_libelle("Courses alimentaire")
        self.assertGreaterEqual(len(sugg_courses["utilises_compte"]), 1)
        self.assertEqual(sugg_courses["utilises_compte"][0]["nom"], "Carrefour")
        self.assertEqual(sugg_courses["utilises_compte"][0]["nb_utilisations"], 3)
        autres_noms = [a["nom"] for a in sugg_courses["autres_tiers"]]
        self.assertIn("ALAN", autres_noms)
        self.assertIn("SNCF", autres_noms)

        # Signal direct : « Cotisation ALAN » remonte ALAN en #1 même avec 0 historique
        sugg_alan = suivi_data.lister_suggestions_tiers_pour_libelle("Cotisation ALAN")
        self.assertEqual(sugg_alan["utilises_compte"][0]["nom"], "ALAN")

        # Libellé vide : tous les tiers actifs dans autres_tiers (A-Z)
        sugg_vide = suivi_data.lister_suggestions_tiers_pour_libelle("")
        self.assertEqual(sugg_vide["utilises_compte"], [])
        self.assertEqual([a["nom"] for a in sugg_vide["autres_tiers"]], ["ALAN", "Carrefour", "SNCF"])

    def test_popup_tiers_raccourcis_creation_rapide(self):
        """Vérifie que [+] (filtre vide) et [F3] (avec filtre saisi) créent directement un tiers."""
        import curses
        from unittest.mock import MagicMock, patch
        from ui.comptabilite_ui.journal_popups import demander_tiers_mouvement_popup

        class _FakeWin:
            def __init__(self, touches):
                self._touches = list(touches)

            def keypad(self, _):
                pass

            def getmaxyx(self):
                return (24, 80)

            def clear(self):
                pass

            def box(self):
                pass

            def addstr(self, *args, **kwargs):
                pass

            def refresh(self):
                pass

            def get_wch(self):
                return self._touches.pop(0)

        fake_stdscr = MagicMock()
        fake_stdscr.getmaxyx.return_value = (30, 100)

        # 1. Touche '+' avec filtre vide -> ouvre la modale de saisie et crée 'ENGIE'
        win_plus = _FakeWin(["+"])
        with (
            patch("curses.curs_set"),
            patch("curses.color_pair", return_value=0),
            patch("curses.newwin", return_value=win_plus),
            patch("ui.composants_ui.saisir_texte_popup_modal", return_value="ENGIE"),
        ):
            res = demander_tiers_mouvement_popup(fake_stdscr, cpt="60610", libelle_cpt="Énergie")
        self.assertIsNotNone(res)
        self.assertEqual(res["nom"], "ENGIE")

        # 2. Saisie 'Canal+' puis [F3] -> '+' est gardé dans le filtre et [F3] crée 'Canal+'
        win_f3 = _FakeWin(["C", "a", "n", "a", "l", "+", curses.KEY_F3])
        with (
            patch("curses.curs_set"),
            patch("curses.color_pair", return_value=0),
            patch("curses.newwin", return_value=win_f3),
        ):
            res2 = demander_tiers_mouvement_popup(fake_stdscr, cpt="60610", libelle_cpt="TV")
        self.assertIsNotNone(res2)
        self.assertEqual(res2["nom"], "Canal+")

    def test_popup_echeance_tiers_affiche_contexte_et_enregistre(self):
        """Vérifie que demander_echeance_tiers_popup affiche sens/montant/tiers et enregistre la date."""
        from unittest.mock import MagicMock, patch
        from modules.comptabilite.journal_data import (
            creer_operation_vide,
            enregistrer_mouvements_operation,
            obtenir_mouvements_operation,
        )
        from modules.tiers.tiers_data import (
            obtenir_echeances_operation,
            synchroniser_tiers_depuis_plan,
        )
        from ui.comptabilite_ui.journal_popups import demander_echeance_tiers_popup

        self.inserer_compte_test("41100", "Clients", annee=2026)
        synchroniser_tiers_depuis_plan(annee=2026)
        id_op, mvts = self._creer_ecriture(
            "10/03/2026",
            "Facture client test",
            [
                ["41100", 125.50, 0.0],
                ["70600", 0.0, 125.50],
            ],
        )
        id_mvt_cl4 = next(m[4] for m in mvts if str(m[0]).strip() == "41100")

        lignes_rendues = []

        class _FakeWin:
            def box(self):
                pass

            def getmaxyx(self):
                return (10, 64)

            def addstr(self, y, x, texte, *args):
                lignes_rendues.append(str(texte))

            def refresh(self):
                pass

        fake_stdscr = MagicMock()
        fake_stdscr.getmaxyx.return_value = (30, 100)

        # 1. Saisie d'une échéance avec nom du tiers affiché
        with (
            patch("curses.color_pair", return_value=0),
            patch("curses.newwin", return_value=_FakeWin()),
            patch("ui.composants_ui.saisir_date_intelligente", return_value="25/04/2026"),
        ):
            demander_echeance_tiers_popup(
                fake_stdscr,
                id_mouvement=id_mvt_cl4,
                cpt="41100",
                libelle_cpt="Clients",
                montant=125.50,
                sens="Débit",
                nom_tiers="ACME",
                echeance_initiale="",
            )

        texte_complet = "\n".join(lignes_rendues)
        self.assertIn("Débit de 125.50 EUR", texte_complet)
        self.assertIn("Tiers     : ACME", texte_complet)
        self.assertEqual(obtenir_echeances_operation(id_op).get(id_mvt_cl4), "25/04/2026")

        # 2. Échap (None) conserve l'échéance initiale
        with (
            patch("curses.color_pair", return_value=0),
            patch("curses.newwin", return_value=_FakeWin()),
            patch("ui.composants_ui.saisir_date_intelligente", return_value=None),
        ):
            demander_echeance_tiers_popup(
                fake_stdscr,
                id_mouvement=id_mvt_cl4,
                cpt="41100",
                libelle_cpt="Clients",
                montant=125.50,
                sens="Débit",
                nom_tiers="ACME",
                echeance_initiale="25/04/2026",
            )
        self.assertEqual(obtenir_echeances_operation(id_op).get(id_mvt_cl4), "25/04/2026")


if __name__ == "__main__":
    unittest.main()
