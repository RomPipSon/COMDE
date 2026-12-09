"""Tests unitaires et d'intégration de l'import de bulletins de paie DGFIP (PAY18E)."""

from datetime import date
from decimal import Decimal

import core.bdd as bdd
import modules.analyse.controles_compta_data as controles_data
from modules.analyse.budget_data import (
    calculer_budget_pour_mois,
    controler_alignement_budget_tresorerie,
)
from modules.banque.banques_data import creer_ou_maj_compte_bancaire
from modules.comptabilite.abonnements_data import (
    lister_echeances_abonnement,
    obtenir_lignes_abonnement,
    obtenir_lignes_echeance,
)
from modules.comptabilite.journal_data import (
    chercher_libelle_compte,
    obtenir_mouvements_operation,
)
from modules.comptabilite.paie_data import (
    appliquer_import_paie,
    charger_config_mapping_paie,
    construire_bulletin_manuel,
    creer_comptes_paie_a_la_volee,
    extraire_valeurs_masque_depuis_lignes,
    lister_abonnements_paie,
    parser_texte_bulletin_dgfip,
    suggerer_libelle_abonnement_paie,
    ventiler_bulletin_paie,
)
from tests.base_test import BaseComptaTestCase

# Extrait fidèle (format pdftotext -layout) d'un bulletin DGFIP PAY18E
EXEMPLE_TEXTE_PAY18E = """
                   DDFIP                                                         BULLETIN                DE          PAYE            N° ORDRE                            A    00001
                   DU                                                                          NOVEMBRE 2026
                                                                                 MOIS   DE
                   PUY DE DOME                                                                                                       TEMPS DE TRAVAIL                    151,67 H
    CODE                                             ÉLÉMENTS                                                            À PAYER               À DÉDUIRE            POUR INFORMATION

101000 TRAITEMENT BRUT                                                                                           €           2387,55
101050 RETENUE PC                                                                                                €                                  265,02
101052 RETENUE PC IMT                                                                                            €                                   21,35
102000 INDEMNITE DE RESIDENCE                                                                                    €             71,62
200039 REMBT DOMICILE-TRAVAIL                                                                                    €            104,04
200042 FORFAIT TELETRAVAIL                                                                                       €             70,56
200106 IND FORF TRAV SUP ADM CEN                                                                                 €            198,88
200321 IND. MENSUELLE TECHNICITE                                                                                 €            106,76
200631 PRIME DE RENDEMENT                                                                                        €            364,74
201800 ACF TECHNICITE                                                                                            €            367,00
201819 ACF SCES CENTRAUX ET ASS.                                                                                 €            608,02
202206 IND. COMPENSATRICE CSG                                                                                    €             84,07
202483 PARTICIPATION PSC OPTIONS                                                                                 €              5,00
202510 PARTICIPATION PREVOYANCE                                                                                  €              7,00
401201 C.S.G. NON DEDUCTIBLE                                                                                     €                                   99,13
401301 C.S.G. DEDUCTIBLE                                                                                         €                                  280,87
401501 C.R.D.S.                                                                                                  €                                   20,65
403301 COTIS PATRON. ALLOC FAMIL                                                                                 €                                                             82,37
501080 COT SAL RAFP                                                                                              €                                    23,88
604970 TRANSFERT PRIMES / POINTS                                                                                 €                                    32,42
720376 ALAN PART FORFAIT.                                                                                        €                                    13,96
720377 ALAN PART SOLIDAIRE                                                                                       €                                    26,83
720378 ALAN ACTION SOCIALE                                                                                       €                                     1,07
720379 ALAN AIDE RETRAITES                                                                                       €                                     0,71
720380 ALAN PART EMPLOYEUR                                                                                       €                                                               34,90
730187 GMF COT. SAL. PREVOYANCE                                                                                  €                                    40,85
011100 NET A PAYER AVANT IMPOT SUR LE REVENU                                                                     €                                                           3548,50
011300 MONTANT NET SOCIAL                                                                                        €                                                           3361,90
558000 IMPOT SUR LE REVENU PRELEVE A LA SOURCE                                                                   €                                  233,00

               NUMÉRO SÉCURITÉ SOCIALE                       €       6914,00              TOTAUX DU MOIS                    4375,24             1059,74                      2571,18
                                                                  COÛT TOTAL                                                                                            TOTAL CHARGES
                                                                  EMPLOYEUR               NET À PAYER                                  3 315,50 €                         PATRONALES

                                                                 MR DUPONT JEAN
                 MIS EN PAIEMENT LE
              26 NOVEMBRE            2026
                  VIRÉ AU COMPTE N°
FR76 3000 4000 0100 0123 4567 830
"""


class TestImportPaieDGFIP(BaseComptaTestCase):
    """Tests du parseur PAY18E, de la ventilation comptable, des modèles et du contrôle TDB."""

    def _preparer_plan_paie(self, inclure_70820: bool = True):
        """Insère les comptes comptables nécessaires à la paie sur l'exercice 2026."""
        self.inserer_compte_test("51210", "Compte joint", sens_naturel="D")
        self.inserer_compte_test("61610", "Prévoyance (GMF)", sens_naturel="D")
        self.inserer_compte_test("61620", "Mutuelle Santé (ALAN)", sens_naturel="D")
        self.inserer_compte_test("63510", "Impôt sur le revenu", sens_naturel="D")
        self.inserer_compte_test(
            "70110", "Traitement Avant PREV MUT et PAS", sens_naturel="C"
        )
        self.inserer_compte_test("70810", "Remboursement Navigo", sens_naturel="C")
        if inclure_70820:
            self.inserer_compte_test("70820", "Forfait télétravail", sens_naturel="C")

    def test_config_xml_mapping_paie(self):
        """Vérifie le chargement déclaratif de config/mapping_paie.xml."""
        cfg = charger_config_mapping_paie()
        self.assertEqual(cfg["parametres"]["compte_banque_defaut"], "51210")
        self.assertEqual(cfg["parametres"]["compte_traitement_residuel"], "70110")
        ids = {r["id"] for r in cfg["regles"]}
        self.assertIn("pas_impot", ids)
        self.assertIn("mutuelle_brut", ids)
        self.assertIn("mutuelle_remb", ids)
        self.assertIn("prevoyance_brut", ids)
        self.assertIn("prevoyance_remb", ids)
        self.assertIn("remb_navigo", ids)
        self.assertIn("forfait_teletravail", ids)

    def test_parsing_et_ventilation_complete_et_modele_12m(self):
        """Vérifie l'extraction PAY18E et la ventilation exacte (avec et sans ponctuels)."""
        self._preparer_plan_paie(inclure_70820=True)
        creer_ou_maj_compte_bancaire(
            "BNP", "Compte joint", "FR7630004000010001234567830", ["51210"]
        )

        ok, msg, bul = parser_texte_bulletin_dgfip(EXEMPLE_TEXTE_PAY18E)
        self.assertTrue(ok, msg)
        self.assertEqual(bul["mois"], 11)
        self.assertEqual(bul["annee"], 2026)
        self.assertEqual(bul["date_paiement"], "26/11/2026")
        self.assertEqual(bul["jour_paiement"], 26)
        self.assertEqual(bul["agent"], "MR DUPONT JEAN")
        self.assertEqual(bul["iban"], "FR7630004000010001234567830")
        self.assertEqual(bul["net_a_payer"], Decimal("3315.50"))
        self.assertTrue(bul["coherence_totaux"])
        self.assertEqual(suggerer_libelle_abonnement_paie(bul), "Salaire Jean")

        # 1. Ventilation complète (inclut forfait télétravail 70820)
        vent = ventiler_bulletin_paie(bul, annee_cible=2026, exclure_ponctuels=False)
        self.assertTrue(vent["equilibre"])
        self.assertEqual(vent["comptes_manquants"], [])
        self.assertEqual(vent["compte_banque"], "51210")
        self.assertIn("IBAN reconnu", vent["source_banque"])
        self.assertEqual(vent["total_debit"], Decimal("3631.92"))
        self.assertEqual(vent["total_credit"], Decimal("3631.92"))

        par_cle = {
            (l["id_compte"], "D" if l["debit"] > 0 else "C"): (
                l["debit"] if l["debit"] > 0 else l["credit"]
            )
            for l in vent["lignes"]
        }
        self.assertAlmostEqual(par_cle[("51210", "D")], 3315.50, places=2)
        self.assertAlmostEqual(par_cle[("63510", "D")], 233.00, places=2)
        self.assertAlmostEqual(par_cle[("61620", "D")], 42.57, places=2)
        self.assertAlmostEqual(par_cle[("61620", "C")], 5.00, places=2)
        self.assertAlmostEqual(par_cle[("61610", "D")], 40.85, places=2)
        self.assertAlmostEqual(par_cle[("61610", "C")], 7.00, places=2)
        self.assertAlmostEqual(par_cle[("70810", "C")], 104.04, places=2)
        self.assertAlmostEqual(par_cle[("70820", "C")], 70.56, places=2)
        self.assertAlmostEqual(par_cle[("70110", "C")], 3445.32, places=2)

        # Vérifie l'extraction du détail de calcul (agrégat 61620 sur 4 codes PAY18E + résiduel 70110)
        ligne_61620_d = next(
            l for l in vent["lignes"] if l["id_compte"] == "61620" and l["debit"] > 0
        )
        self.assertTrue(
            any("Agrégat (4 lignes)" in d for d in ligne_61620_d["details_calcul"])
        )
        ligne_70110 = next(l for l in vent["lignes"] if l["id_compte"] == "70110")
        self.assertTrue(
            any("Solde d'équilibre" in d for d in ligne_70110["details_calcul"])
        )
        # Vérifie l'extraction fiscale (montant imposable du mois calculé/lu = 3530.36 €)
        self.assertEqual(bul["montant_imposable_mois"], Decimal("3530.36"))
        self.assertEqual(bul["pas_preleve"], Decimal("233.00"))

        # 2. Ventilation modèle 12 mois (exclut 70820 ponctuel) :
        # 51210 baisse de 70.56 € (3244.94 €) et 70110 reste strictement à 3445.32 €
        vent_m = ventiler_bulletin_paie(bul, annee_cible=2026, exclure_ponctuels=True)
        self.assertTrue(vent_m["equilibre"])
        self.assertEqual(vent_m["net_a_payer_retenu"], Decimal("3244.94"))
        self.assertEqual(vent_m["montant_residuel"], Decimal("3445.32"))
        self.assertEqual(len(vent_m["ponctuels_exclus"]), 1)
        self.assertNotIn("70820", {l["id_compte"] for l in vent_m["lignes"]})

    def test_creation_compte_a_la_volee(self):
        """Vérifie la détection d'un compte manquant (70820) et sa création à la volée."""
        self._preparer_plan_paie(inclure_70820=False)
        ok, _, bul = parser_texte_bulletin_dgfip(EXEMPLE_TEXTE_PAY18E)
        self.assertTrue(ok)

        vent = ventiler_bulletin_paie(bul, annee_cible=2026, exclure_ponctuels=False)
        manquants = vent["comptes_manquants"]
        self.assertEqual([m["id_compte"] for m in manquants], ["70820"])

        # Refus d'appliquer tant que le compte manque
        ok_refus, msg_refus, _ = appliquer_import_paie(
            bul, vent, mode="CREER_MODELE", annee_cible=2026
        )
        self.assertFalse(ok_refus)
        self.assertIn("70820", msg_refus)

        # Création à la volée
        ok_cr, msg_cr, nb_cr = creer_comptes_paie_a_la_volee(2026, manquants)
        self.assertTrue(ok_cr, msg_cr)
        self.assertEqual(nb_cr, 1)
        self.assertEqual(chercher_libelle_compte("70820", annee=2026), "Forfait télétravail")

        # Nouvelle ventilation -> plus aucun compte manquant
        vent2 = ventiler_bulletin_paie(bul, annee_cible=2026, exclure_ponctuels=False)
        self.assertEqual(vent2["comptes_manquants"], [])

    def test_cycle_complet_modele_mensuel_budget_et_controle_tdb(self):
        """Teste CREER_MODELE (01/01), MAJ_ECHEANCE + comptabilisation, Budget et contrôle TDB."""
        self._preparer_plan_paie(inclure_70820=True)
        ok, _, bul = parser_texte_bulletin_dgfip(EXEMPLE_TEXTE_PAY18E)
        self.assertTrue(ok)

        # 1. Création du modèle annuel en début d'année (sans ponctuels -> 12 mois types)
        vent_modele = ventiler_bulletin_paie(
            bul, annee_cible=2026, exclure_ponctuels=True
        )
        ok_c, msg_c, res_c = appliquer_import_paie(
            bulletin=bul,
            ventilation=vent_modele,
            mode="CREER_MODELE",
            annee_cible=2026,
            libelle_abonnement="Salaire Jean",
            date_debut_modele="01/01/2026",
        )
        self.assertTrue(ok_c, msg_c)
        id_abo = res_c["id_abonnement"]
        self.assertIsNotNone(id_abo)

        # Vérifie que l'abonnement est bien détecté comme paie et possède 12 échéances
        abos_paie = lister_abonnements_paie(annee=2026)
        self.assertEqual(len(abos_paie), 1)
        self.assertEqual(abos_paie[0]["id_abonnement"], id_abo)

        echs = lister_echeances_abonnement(id_abo, annee=2026)
        self.assertEqual(len(echs), 12)
        lignes_mod = obtenir_lignes_abonnement(id_abo)
        self.assertEqual(len(lignes_mod), 8)  # 9 lignes moins 70820 exclu

        # 2. Vérifie l'intégration Budget & l'alignement strict Budget <-> Trésorerie
        res_align = controler_alignement_budget_tresorerie(annee=2026)
        self.assertEqual(res_align["ecart_bouclage_treso"], Decimal("0.00"))
        self.assertEqual(res_align["anomalies_echeances"], [])

        bud_nov = calculer_budget_pour_mois(2026, 11)
        # Produits : 70110 (3445.32) + 70810 (104.04) = 3549.36 €
        # Charges  : 63510 (233.00) + 61620 net (42.57 - 5.00 = 37.57) + 61610 net (40.85 - 7.00 = 33.85) = 304.42 €
        # Flux net : 3549.36 - 304.42 = 3244.94 € (== Net bancaire 51210 du modèle 12m !)
        self.assertEqual(
            bud_nov["valeurs"]["produits_encaissables"], Decimal("3549.36")
        )
        self.assertEqual(
            bud_nov["valeurs"]["charges_decaissables"], Decimal("304.42")
        )
        self.assertEqual(bud_nov["flux_prevu"], Decimal("3244.94"))

        # 3. Contrôle Tableau de bord : au 28/11/2026, les 11 paies Jan->Nov A_VENIR sont signalées
        alertes = controles_data.controle_paies_en_attente(2026, date(2026, 11, 28), {})
        self.assertEqual(len(alertes), 11)
        self.assertTrue(all(a["severite"] == "ALERTE" for a in alertes))

        # 4. Import mensuel de Novembre (avec télétravail 70820) + comptabilisation au Journal
        vent_nov = ventiler_bulletin_paie(
            bul, annee_cible=2026, exclure_ponctuels=False
        )
        ok_m, msg_m, res_m = appliquer_import_paie(
            bulletin=bul,
            ventilation=vent_nov,
            mode="MAJ_ECHEANCE",
            annee_cible=2026,
            id_abonnement=id_abo,
            comptabiliser=True,
        )
        self.assertTrue(ok_m, msg_m)
        self.assertIsNotNone(res_m["id_op"])

        # Vérifie que l'écriture au Journal possède bien les 9 lignes et 70820 = 70.56 €
        mvts = obtenir_mouvements_operation(res_m["id_op"])
        self.assertEqual(len(mvts), 9)
        self.assertIn("70820", {m[0] for m in mvts})

        # Vérifie que Décembre est resté sur le modèle 12m (8 lignes, sans 70820)
        ech_dec = next(e for e in lister_echeances_abonnement(id_abo, 2026) if e["mois"] == 12)
        lignes_dec = obtenir_lignes_echeance(ech_dec["id_echeance"])
        self.assertEqual(len(lignes_dec), 8)

        # Contrôle TDB : Novembre est maintenant comptabilisé -> plus que 10 alertes (Jan->Oct)
        alertes_apres = controles_data.controle_paies_en_attente(
            2026, date(2026, 11, 28), {}
        )
        self.assertEqual(len(alertes_apres), 10)
        self.assertFalse(any("Novembre 2026" in a["titre"] for a in alertes_apres))

    def test_saisie_manuelle_masque_xml_et_preremplissage(self):
        """Vérifie le masque de saisie manuelle XML et l'extraction de pré-remplissage."""
        self._preparer_plan_paie(inclure_70820=True)
        self.inserer_compte_test("51220", "Banque Épouse", sens_naturel="D")

        montants = {
            "pas_impot": Decimal("233.00"),
            "mutuelle_brut": Decimal("42.57"),
            "mutuelle_remb": Decimal("5.00"),
            "prevoyance_brut": Decimal("40.85"),
            "prevoyance_remb": Decimal("7.00"),
            "remb_navigo": Decimal("104.04"),
            "forfait_teletravail": Decimal("70.56"),
        }
        ok, msg, bul = construire_bulletin_manuel(
            annee=2026,
            mois=11,
            net_a_payer=Decimal("3315.50"),
            montants_par_regle=montants,
            date_paiement="26/11/2026",
            compte_banque="51220",
            agent="Salaire Épouse",
        )
        self.assertTrue(ok, msg)
        self.assertEqual(bul["source_saisie"], "MANUELLE")

        vent = ventiler_bulletin_paie(bul, annee_cible=2026, exclure_ponctuels=False)
        self.assertTrue(vent["equilibre"])
        self.assertEqual(vent["compte_banque"], "51220")
        self.assertEqual(vent["source_banque"], "saisie manuelle")
        self.assertEqual(vent["montant_residuel"], Decimal("3445.32"))
        self.assertEqual(vent["total_debit"], Decimal("3631.92"))

        # Vérifie le pré-remplissage inverse depuis les lignes ventilées
        extrait = extraire_valeurs_masque_depuis_lignes(vent["lignes"])
        self.assertEqual(extrait["compte_banque"], "51220")
        self.assertEqual(extrait["net_a_payer"], Decimal("3315.50"))
        self.assertEqual(extrait["montants_regles"]["pas_impot"], Decimal("233.00"))
        self.assertEqual(extrait["montants_regles"]["mutuelle_brut"], Decimal("42.57"))
        self.assertEqual(extrait["montants_regles"]["mutuelle_remb"], Decimal("5.00"))
        self.assertEqual(
            extrait["montants_regles"]["forfait_teletravail"], Decimal("70.56")
        )
