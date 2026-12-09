"""Tests unitaires de l'initialisation d'une base de test réaliste et du Défi d'audit."""

import os
import tempfile
import unittest
import zipfile

import core.bdd as bdd
from modules.analyse.bilan_data import calculer_bilan
from modules.analyse.controles_compta_data import executer_controles_comptables
from modules.debug_profil_perso import (
    charger_fichier_profil_perso,
    construire_fichier_profil_perso,
)
from modules.debug_test_seeder import (
    NB_ERREURS_CONTROLE_MAX,
    NB_ERREURS_DEFI_MAX,
    NB_ERREURS_SILENCIEUSES_MAX,
    evaluer_defi_anomalies,
    initialiser_base_test_realiste,
)
from modules.tiers.tiers_data import lettrer_mouvements_manuellement
from tests.base_test import BaseComptaTestCase


class TestDebugBaseTestRealisteEtDefi(BaseComptaTestCase):
    """Vérifie la génération propre sur période choisie et le mode jeu/défi d'audit."""

    def test_base_propre_sur_periode_trimestrielle_sans_anomalie(self):
        """Vérifie 0 compte à l'envers, Bilan bouclé, budget ciblé et relevé bancaire assorti."""
        ok, msg, resume = initialiser_base_test_realiste(
            mois_debut=1, mois_fin=3, nb_erreurs=0, annee=2026
        )
        self.assertTrue(ok, msg)
        self.assertEqual(resume["mois_debut"], 1)
        self.assertEqual(resume["mois_fin"], 3)
        self.assertEqual(resume["nb_erreurs_defi"], 0)
        self.assertEqual(resume["nb_a_rapprocher"], 2)
        self.assertGreater(resume["nb_rapprochees"], 15)

        # 1. Bilan bouclé à 0,00 €
        bilan = calculer_bilan(annee=2026, date_debut="01/01/2026", date_fin="31/12/2026")
        self.assertTrue(bilan["controle"]["est_boucle"], f"Bilan non bouclé : {bilan['controle']}")

        # 2. Aucun compte à l'envers, aucune pièce déséquilibrée, immo cohérente, 0 mouvement 4/6/7 sans tiers
        ids_critiques = {
            "comptes_a_lenvers",
            "pieces_desequilibrees",
            "coherence_immobilisations",
            "tiers_soldes_non_lettres",
            "doublons_potentiels_journal",
            "concordance_banque_obsolete",
            "imputations_tiers_atypiques",
            "mouvements_sans_tiers",
        }
        alertes = [
            a
            for a in executer_controles_comptables(2026)
            if a.get("controle_id") in ids_critiques
        ]
        self.assertEqual(
            alertes,
            [],
            f"Des anomalies inattendues ont été détectées sur base propre : {alertes}",
        )

        # 3. Budget présent uniquement pour mois=0 et mois=1..3
        conn = bdd.get_connection()
        try:
            mois_budget = sorted(
                int(r["mois"])
                for r in conn.execute(
                    "SELECT DISTINCT mois FROM budget_lignes WHERE annee = 2026;"
                ).fetchall()
            )
            self.assertEqual(mois_budget, [0, 1, 2, 3])

            # Moyens de paiement bancaires renseignés
            nb_mp = conn.execute(
                "SELECT COUNT(*) AS n FROM mouvements_moyens_paiement;"
            ).fetchone()["n"]
            self.assertGreater(nb_mp, 15)

            # Dates d'échéance tiers renseignées
            nb_ech = conn.execute(
                "SELECT COUNT(*) AS n FROM mouvements_tiers WHERE date_echeance IS NOT NULL;"
            ).fetchone()["n"]
            self.assertGreaterEqual(nb_ech, 3)

            # Abonnements bornés à la période (mois 1..3 + 1 mois A_VENIR = 4 mois par abo = 8 lignes)
            nb_abo_ech = conn.execute(
                "SELECT COUNT(*) AS n FROM abonnements_echeances WHERE annee = 2026;"
            ).fetchone()["n"]
            self.assertEqual(nb_abo_ech, 8)
            nb_abo_avenir = conn.execute(
                "SELECT COUNT(*) AS n FROM abonnements_echeances WHERE annee = 2026 AND statut = 'A_VENIR';"
            ).fetchone()["n"]
            self.assertEqual(nb_abo_avenir, 2)
        finally:
            conn.close()

        # 4. Aucun défi actif
        defi = evaluer_defi_anomalies(2026)
        self.assertFalse(defi["actif"])

    def test_defi_audit_toutes_erreurs_repartition_et_detection_corrections(self):
        """Vérifie la mémorisation des 31 erreurs (16 contrôles + 15 silencieuses) et le calcul temps réel."""
        ok, msg, resume = initialiser_base_test_realiste(
            mois_debut=1,
            mois_fin=3,
            nb_erreurs=NB_ERREURS_DEFI_MAX,
            annee=2026,
            nb_erreurs_silencieuses=NB_ERREURS_SILENCIEUSES_MAX,
        )
        self.assertTrue(ok, msg)
        self.assertEqual(resume["nb_erreurs_defi"], NB_ERREURS_DEFI_MAX)
        self.assertEqual(NB_ERREURS_CONTROLE_MAX, 16)
        self.assertEqual(NB_ERREURS_SILENCIEUSES_MAX, 15)

        defi = evaluer_defi_anomalies(2026)
        self.assertTrue(defi["actif"])
        self.assertEqual(defi["total"], NB_ERREURS_DEFI_MAX)
        self.assertEqual(defi["corrigees"], 0)
        self.assertEqual(
            sum(1 for a in defi["anomalies"] if a["est_silencieuse"]),
            NB_ERREURS_SILENCIEUSES_MAX,
        )

        # Le solde final du relevé doit inclure toutes les lignes d'anomalies -> concordance = 0.00 €
        from modules.banque.banques_data import calculer_etat_concordance_bancaire

        etat_conc = calculer_etat_concordance_bancaire(
            resume["id_compte_banque"], annee=2026
        )
        self.assertAlmostEqual(etat_conc["ecart"], 0.0, places=2)
        self.assertTrue(etat_conc["est_conforme"])

        # Corriger 12 anomalies variées (dont les 5 nouvelles : ENVELOPPE_NON_RAPATRIEE,
        # PETIT_ECART_BANCAIRE_OFX, SANTE_NON_LETTREE, PAIE_MAL_VENTILEE, EMPRUNT_ASSURANCE_OUBLIEE) :
        conn = bdd.get_connection()
        try:
            # 1) TIERS_SOLDE_NON_LETTRE (40150)
            ids_40150 = [
                int(r["id_mouvement"])
                for r in conn.execute(
                    """
                    SELECT m.id_mouvement
                    FROM mouvements m
                    JOIN operations o ON o.id_op = m.id_op
                    WHERE o.annee = 2026 AND m.id_compte = '40150';
                    """
                ).fetchall()
            ]
            # 2) RELEVE_BANQUE_OUBLIE
            conn.execute(
                "UPDATE releves_lignes SET est_ecarte = 1 WHERE fitid LIKE 'DEFI_OUBLI_%';"
            )
            # 3) FAUX_A_NOUVEAU (silencieuse)
            conn.execute(
                "UPDATE operations SET type_op = 'COURANTE' WHERE annee = 2026 AND type_op = 'OUVERTURE' AND libelle NOT LIKE 'Bilan d''ouverture%';"
            )
            # 4) PIECE_SANS_LIBELLE (contrôle)
            conn.execute(
                "UPDATE operations SET libelle = 'Libellé complété' WHERE annee = 2026 AND TRIM(libelle) = '';"
            )
            # 5) ABONNEMENT_EN_RETARD (contrôle)
            conn.execute(
                "UPDATE abonnements_echeances SET statut = 'COMPTABILISEE' WHERE annee = 2026 AND statut = 'A_VENIR';"
            )
            # 8) PETIT_ECART_BANCAIRE_OFX (contrôle)
            conn.execute(
                "UPDATE releves_lignes SET est_ecarte = 1 WHERE fitid LIKE 'DEFI_ECART_OFX_%';"
            )
            import json as _json

            def _meta_code(code_an: str) -> dict:
                r_m = conn.execute(
                    "SELECT meta_json FROM debug_defi_anomalies WHERE annee = 2026 AND code_anomalie = ?;",
                    (code_an,),
                ).fetchone()
                return _json.loads(r_m["meta_json"])

            # 9) ENVELOPPE_NON_RAPATRIEE (contrôle) -> rapatrier l'enveloppe (Crédit 51720 / Débit 51210)
            m_env = _meta_code("ENVELOPPE_NON_RAPATRIEE")
            cur_r = conn.execute(
                "INSERT INTO operations (date_op, annee, libelle, type_op, num_piece) VALUES ('28/03/2026', 2026, 'Rapatriement enveloppe', 'COURANTE', 9999);"
            )
            id_op_rap = cur_r.lastrowid
            conn.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, '51210', ?, 0.0, 0);",
                (id_op_rap, float(m_env["montant"])),
            )
            conn.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, 0.0, ?, 0);",
                (id_op_rap, m_env["compte_enveloppe"], float(m_env["montant"])),
            )
            # 10) SANTE_NON_LETTREE (contrôle) -> lettrer la créance 43100
            conn.execute(
                "UPDATE mouvements_tiers SET code_lettrage = 'ZZ' WHERE id_mouvement = ?;",
                (int(_meta_code("SANTE_NON_LETTREE")["id_mouvement_creance"]),),
            )
            # 11) PAIE_MAL_VENTILEE (silencieuse) -> ajouter ligne 63510
            conn.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, '63510', 200.0, 0.0, 0);",
                (int(_meta_code("PAIE_MAL_VENTILEE")["id_op"]),),
            )
            # 12) EMPRUNT_ASSURANCE_OUBLIEE (silencieuse) -> ajouter ligne 66120
            conn.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, '66120', 30.0, 0.0, 0);",
                (int(_meta_code("EMPRUNT_ASSURANCE_OUBLIEE")["id_op"]),),
            )
            conn.commit()
        finally:
            conn.close()

        ok_let, msg_let = lettrer_mouvements_manuellement("40150", ids_40150, annee=2026)
        self.assertTrue(ok_let, msg_let)

        # 6) TIERS_IMPUTATION_ATYPIQUE & 7) TIERS_DOUBLON_ORTHOGRAPHE
        from modules.tiers.tiers_suivi_data import (
            corriger_compte_mouvement,
            fusionner_partenaires,
            lister_doublons_potentiels,
            lister_mouvements_partenaire,
            lister_tous_partenaires,
        )

        p_carrefour = next(
            p for p in lister_tous_partenaires() if p["nom"].lower() == "carrefour"
        )
        mvts_atyp = lister_mouvements_partenaire(
            p_carrefour["id_partenaire"], annee=2026, id_compte="64321"
        )
        self.assertEqual(len(mvts_atyp), 1)
        ok_corr, msg_corr = corriger_compte_mouvement(mvts_atyp[0]["id_mouvement"], "60641")
        self.assertTrue(ok_corr, msg_corr)

        paires_dup = lister_doublons_potentiels()
        paire_carrefor = next(
            p for p in paires_dup if p["source"]["nom"].upper() == "CARREFOR"
        )
        ok_fus, msg_fus = fusionner_partenaires(
            paire_carrefor["source"]["id_partenaire"],
            paire_carrefor["cible"]["id_partenaire"],
        )
        self.assertTrue(ok_fus, msg_fus)

        defi_apres = evaluer_defi_anomalies(2026)
        self.assertEqual(defi_apres["total"], NB_ERREURS_DEFI_MAX)
        self.assertEqual(defi_apres["corrigees"], 12)

    def test_defi_audit_repartition_silencieuses_personnalisee(self):
        """Vérifie que l'utilisateur peut choisir exactement le nombre d'anomalies silencieuses."""
        ok, msg, _ = initialiser_base_test_realiste(
            mois_debut=1,
            mois_fin=2,
            nb_erreurs=5,
            annee=2026,
            nb_erreurs_silencieuses=3,
        )
        self.assertTrue(ok, msg)
        defi = evaluer_defi_anomalies(2026)
        self.assertEqual(defi["total"], 5)
        self.assertEqual(sum(1 for a in defi["anomalies"] if a["est_silencieuse"]), 3)
        self.assertEqual(sum(1 for a in defi["anomalies"] if not a["est_silencieuse"]), 2)

    def test_defi_audit_ui_indice_et_solution_par_erreur_selectionnee(self):
        """Vérifie que [I] et [R] ne révèlent que l'anomalie sélectionnée via ↑/↓ et affichent le tag SILENCIEUSE."""
        import curses
        from unittest.mock import MagicMock, patch

        import ui.debug_menu as debug_menu

        ok, msg, _ = initialiser_base_test_realiste(
            mois_debut=1,
            mois_fin=2,
            nb_erreurs=3,
            annee=2026,
            nb_erreurs_silencieuses=1,
        )
        self.assertTrue(ok, msg)
        defi = evaluer_defi_anomalies(2026)
        an0, an1, an2 = defi["anomalies"]

        rendus = []

        class FakeStdscr:
            def __init__(self, touches):
                self._touches = list(touches)
                self._lignes = {}

            def clear(self):
                self._lignes = {}

            def getmaxyx(self):
                return (30, 140)

            def addstr(self, y, x, text, *args):
                self._lignes[y] = self._lignes.get(y, "") + str(text)

            def refresh(self):
                rendus.append(dict(self._lignes))

            def getch(self):
                return self._touches.pop(0) if self._touches else ord("q")

        fake_scr = FakeStdscr(
            [curses.KEY_DOWN, ord("i"), curses.KEY_DOWN, ord("r"), ord("q")]
        )
        with (
            patch("ui.debug_menu.curses.curs_set"),
            patch("ui.debug_menu.curses.color_pair", return_value=0),
        ):
            debug_menu.formulaire_init_base_test_realiste_debug(fake_scr, MagicMock())

        dernier = rendus[-1]
        # Vérifie que le tag [SILENCIEUSE] apparaît bien dans les lignes rendues
        texte_lignes = dernier[10] + dernier[11] + dernier[12]
        self.assertIn("[SILENCIEUSE]", texte_lignes)
        self.assertIn("[CONTRÔLE]", texte_lignes)
        # Ligne 10 = #1 (toujours masquée)
        self.assertIn("#1", dernier[10])
        self.assertNotIn(an0["indice"], dernier[10])
        self.assertNotIn(an0["solution"], dernier[10])
        # Ligne 11 = #2 (indice révélé, pas la solution)
        self.assertIn(an1["indice"][:25], dernier[11])
        self.assertNotIn(an1["solution"], dernier[11])
        # Ligne 12 = #3 (solution révélée)
        self.assertIn(an2["solution"][:25], dernier[12])

    def _creer_sources_perso_temporaires(self, dossier: str) -> tuple[str, str]:
        """Crée un Pack XML de référentiels réaliste et un .ods minimal dans `dossier`."""
        chemin_xml = os.path.join(dossier, "referentiels_test.xml")
        xml_contenu = """<?xml version='1.0' encoding='utf-8'?>
<pack_referentiels version="1">
    <meta>
        <date_export>05/12/2026 10:00:00</date_export>
        <exercice_source>2027</exercice_source>
        <blocs>plan_de_comptes,tiers,banques,abonnements,budget_modele,immobilisations,configs_xml</blocs>
    </meta>
    <plan_de_comptes>
        <compte id="1" libelle="CAPITAUX" parent="" classe="1" est_racine="1" sens="C" sens_force="1" ancien_compte="" description="" est_budgetaire="0" />
        <compte id="2" libelle="IMMOBILISATIONS" parent="" classe="2" est_racine="1" sens="D" sens_force="1" ancien_compte="" description="" est_budgetaire="0" />
        <compte id="4" libelle="TIERS" parent="" classe="4" est_racine="1" sens="A" sens_force="0" ancien_compte="" description="" est_budgetaire="0" />
        <compte id="5" libelle="FINANCIERS" parent="" classe="5" est_racine="1" sens="D" sens_force="0" ancien_compte="" description="" est_budgetaire="0" />
        <compte id="6" libelle="CHARGES" parent="" classe="6" est_racine="1" sens="D" sens_force="0" ancien_compte="" description="" est_budgetaire="1" />
        <compte id="7" libelle="PRODUITS" parent="" classe="7" est_racine="1" sens="C" sens_force="0" ancien_compte="" description="" est_budgetaire="1" />
        <compte id="10100" libelle="Patrimoine initial" parent="1" classe="1" est_racine="0" sens="C" sens_force="0" ancien_compte="101" description="" est_budgetaire="0" />
        <compte id="10600" libelle="Réserves" parent="1" classe="1" est_racine="0" sens="C" sens_force="0" ancien_compte="106" description="" est_budgetaire="0" />
        <compte id="16412" libelle="Emprunt immobilier BNP" parent="1" classe="1" est_racine="0" sens="C" sens_force="0" ancien_compte="1612" description="" est_budgetaire="0" />
        <compte id="21300" libelle="Constructions" parent="2" classe="2" est_racine="0" sens="D" sens_force="0" ancien_compte="213" description="" est_budgetaire="0" />
        <compte id="21830" libelle="Matériel Hitech" parent="2" classe="2" est_racine="0" sens="D" sens_force="0" ancien_compte="2183" description="" est_budgetaire="0" />
        <compte id="27110" libelle="Epargne de précaution" parent="2" classe="2" est_racine="0" sens="D" sens_force="0" ancien_compte="2611" description="" est_budgetaire="0" />
        <compte id="28183" libelle="Amortissement Hitech" parent="2" classe="2" est_racine="0" sens="C" sens_force="0" ancien_compte="28183" description="" est_budgetaire="0" />
        <compte id="40150" libelle="Dettes - Amis" parent="4" classe="4" est_racine="0" sens="C" sens_force="0" ancien_compte="405" description="" est_budgetaire="0" />
        <compte id="40160" libelle="Dettes - Commerçants" parent="4" classe="4" est_racine="0" sens="C" sens_force="0" ancien_compte="406" description="" est_budgetaire="0" />
        <compte id="41160" libelle="Créances - Commerçants" parent="4" classe="4" est_racine="0" sens="D" sens_force="0" ancien_compte="416" description="" est_budgetaire="0" />
        <compte id="43100" libelle="Créances - Sécurité Sociale" parent="4" classe="4" est_racine="0" sens="D" sens_force="0" ancien_compte="431" description="" est_budgetaire="0" />
        <compte id="51210" libelle="BNP - COMPTE JOINT" parent="5" classe="5" est_racine="0" sens="D" sens_force="0" ancien_compte="5121" description="" est_budgetaire="0" />
        <compte id="51710" libelle="Epargne - Entretien voiture" parent="5" classe="5" est_racine="0" sens="D" sens_force="0" ancien_compte="2621" description="" est_budgetaire="0" />
        <compte id="51720" libelle="Epargne - Vacances" parent="5" classe="5" est_racine="0" sens="D" sens_force="0" ancien_compte="2622" description="" est_budgetaire="0" />
        <compte id="53010" libelle="Caisse - Porte monnaie" parent="5" classe="5" est_racine="0" sens="D" sens_force="0" ancien_compte="531" description="" est_budgetaire="0" />
        <compte id="60101" libelle="Électricité" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="6011" description="" est_budgetaire="1" />
        <compte id="60641" libelle="Courses alimentaires" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="6061" description="" est_budgetaire="1" />
        <compte id="61600" libelle="Primes d'assurances" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="616" description="" est_budgetaire="1" />
        <compte id="61610" libelle="Prévoyance (GMF)" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="617" description="" est_budgetaire="1" />
        <compte id="61620" libelle="Mutuelle Santé (ALAN)" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="618" description="" est_budgetaire="1" />
        <compte id="62620" libelle="Téléphonie" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="6262" description="" est_budgetaire="1" />
        <compte id="62630" libelle="Internet" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="6263" description="" est_budgetaire="1" />
        <compte id="63510" libelle="Impot sur le revenu" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="631" description="" est_budgetaire="1" />
        <compte id="63520" libelle="Taxe Foncière" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="632" description="" est_budgetaire="1" />
        <compte id="64210" libelle="Carburant" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="6421" description="" est_budgetaire="1" />
        <compte id="64220" libelle="Entretien voiture" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="6422" description="" est_budgetaire="1" />
        <compte id="64321" libelle="Restaurant" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="64304" description="" est_budgetaire="1" />
        <compte id="64410" libelle="Hébergement vacances" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="64401" description="" est_budgetaire="1" />
        <compte id="65111" libelle="Pension alimentaire" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="6511" description="" est_budgetaire="1" />
        <compte id="66110" libelle="Intérêts emprunt" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="661" description="" est_budgetaire="1" />
        <compte id="66120" libelle="Assurance emprunt" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="662" description="" est_budgetaire="1" />
        <compte id="68100" libelle="Dotations amortissements" parent="6" classe="6" est_racine="0" sens="D" sens_force="0" ancien_compte="681" description="" est_budgetaire="1" />
        <compte id="70110" libelle="Traitement" parent="7" classe="7" est_racine="0" sens="C" sens_force="0" ancien_compte="701" description="" est_budgetaire="1" />
        <compte id="74110" libelle="Remboursement Médecin" parent="7" classe="7" est_racine="0" sens="C" sens_force="0" ancien_compte="7411" description="" est_budgetaire="1" />
    </plan_de_comptes>
    <tiers>
        <auxiliaires_cl4>
            <tiers_cl4 id_tiers="40160" type_tiers="FOURNISSEUR" nom="Dettes - Commerçants" adresse="" telephone="" email="" iban="" notes="" delai_paiement_jours="30" actif="1" />
            <tiers_cl4 id_tiers="43100" type_tiers="AUTRE" nom="Créances - Sécurité Sociale" adresse="" telephone="" email="" iban="" notes="" delai_paiement_jours="30" actif="1" />
        </auxiliaires_cl4>
        <repertoire>
            <partenaire nom="BNP" id_tiers_cl4="" actif="1" />
            <partenaire nom="BOUYGUES" id_tiers_cl4="" actif="1" />
            <partenaire nom="MAIF" id_tiers_cl4="" actif="1" />
        </repertoire>
    </tiers>
    <banques>
        <compte_bancaire nom_banque="BNP" libelle="COMPTE JOINT" iban="FR7630004000010001234567830" bic="BNPAFRPPXXX" code_banque_ofx="30004" numero_compte_ofx="00012345678" solde_initial="0.00" actif="1" est_principal="1" type_compte="BANQUE">
            <liaison id_compte="51210" />
        </compte_bancaire>
        <compte_bancaire nom_banque="Caisse" libelle="Porte Monnaie" iban="CAISSE-53010" bic="" code_banque_ofx="" numero_compte_ofx="" solde_initial="0.00" actif="1" est_principal="0" type_compte="CAISSE">
            <liaison id_compte="53010" />
        </compte_bancaire>
    </banques>
    <abonnements>
        <abonnement libelle="BOX INTERNET - BOUYGUES" date_debut="01/01/2027" date_fin="" jour_prelevement="15" montant="36.06" compte_debit="62630" compte_credit="51210" moyen_paiement="Prélèvement" actif="1" partenaire="BOUYGUES" />
        <abonnement libelle="TAXE FONCIERE 2027" date_debut="01/10/2027" date_fin="31/10/2027" jour_prelevement="20" montant="3899.00" compte_debit="63520" compte_credit="51210" moyen_paiement="Prélèvement" actif="1" partenaire="DGFIP" />
        <abonnement libelle="Emprunt immobilier BNP" date_debut="05/07/2024" date_fin="05/06/2044" jour_prelevement="5" montant="749.90" compte_debit="16412" compte_credit="51210" moyen_paiement="Prélèvement" actif="1" partenaire="BNP">
            <lignes_modele>
                <ligne ordre="0" compte="16412" debit="334.96" credit="0.00" />
                <ligne ordre="1" compte="66110" debit="364.80" credit="0.00" />
                <ligne ordre="2" compte="66120" debit="50.14" credit="0.00" />
                <ligne ordre="3" compte="51210" debit="0.00" credit="749.90" />
            </lignes_modele>
        </abonnement>
    </abonnements>
    <budget_modele>
        <ligne_budget id_rubrique="produits_encaissables" id_compte="70110" montant="5500.00" />
        <ligne_budget id_rubrique="charges_decaissables" id_compte="60641" montant="450.00" />
        <ligne_budget id_rubrique="charges_decaissables" id_compte="62630" montant="36.06" />
    </budget_modele>
    <immobilisations>
        <immobilisation libelle="TELEVISEUR Test" id_compte_immo="21830" id_compte_amort="28183" id_compte_dotation="68100" date_acquisition="01/07/2024" valeur_origine="500.00" duree_annees="10" methode="LINEAIRE_PCG" statut="ACTIF" commentaire="" date_creation="01/01/2026 10:00:00" date_sortie="" motif_sortie="" vnc_sortie="0.00">
            <annuite annee_exercice="2025" base_amortissable="500.00" montant_annuite="50.00" amort_cumule="75.00" vnc_fin="425.00" statut="ANTERIEUR" est_manuel="1" />
            <annuite annee_exercice="2026" base_amortissable="500.00" montant_annuite="50.00" amort_cumule="125.00" vnc_fin="375.00" statut="ANTERIEUR" est_manuel="1" />
            <annuite annee_exercice="2027" base_amortissable="500.00" montant_annuite="50.00" amort_cumule="175.00" vnc_fin="325.00" statut="A_COMPTABILISER" est_manuel="1" />
        </immobilisation>
    </immobilisations>
    <configs_xml>
        <fichier_config nom="enveloppes_livret.xml">&lt;?xml version="1.0" encoding="UTF-8"?&gt;
&lt;enveloppes_livret compte_courant="51210" seuil_alerte="100"&gt;
    &lt;enveloppe compte="51710" charges="64220" libelle="Entretien voiture" actif="1" /&gt;
    &lt;enveloppe compte="51720" charges="644" libelle="Vacances" actif="1" /&gt;
&lt;/enveloppes_livret&gt;</fichier_config>
    </configs_xml>
</pack_referentiels>
"""
        with open(chemin_xml, "w", encoding="utf-8") as f:
            f.write(xml_contenu)

        chemin_ods = os.path.join(dossier, "compta_2026_test.ods")
        content_xml = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
    xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
  <office:body><office:spreadsheet>
    <table:table table:name="RBE 2025">
      <table:table-row>
        <table:table-cell/><table:table-cell/><table:table-cell/>
        <table:table-cell><text:p>5121</text:p></table:table-cell>
        <table:table-cell><text:p>CCJ BNP</text:p></table:table-cell>
        <table:table-cell><text:p>4 200,00 €</text:p></table:table-cell>
        <table:table-cell/><table:table-cell/><table:table-cell/>
        <table:table-cell><text:p>1612</text:p></table:table-cell>
        <table:table-cell><text:p>Emprunt BNP</text:p></table:table-cell>
        <table:table-cell><text:p>120 000,00 €</text:p></table:table-cell>
      </table:table-row>
    </table:table>
    <table:table table:name="MATRICE">
      <table:table-row>
        <table:table-cell><text:p>9999</text:p></table:table-cell>
        <table:table-cell><text:p>NOVEMBRE</text:p></table:table-cell>
        <table:table-cell><text:p>26/11/26</text:p></table:table-cell>
        <table:table-cell><text:p>5121</text:p></table:table-cell>
        <table:table-cell><text:p>CCJ BNP</text:p></table:table-cell>
        <table:table-cell><text:p>PAIE MENSUELLE AGENT A</text:p></table:table-cell>
        <table:table-cell><text:p>3 315,50 €</text:p></table:table-cell>
        <table:table-cell><text:p></text:p></table:table-cell>
      </table:table-row>
      <table:table-row>
        <table:table-cell><text:p>9999</text:p></table:table-cell>
        <table:table-cell><text:p>NOVEMBRE</text:p></table:table-cell>
        <table:table-cell><text:p>26/11/26</text:p></table:table-cell>
        <table:table-cell><text:p>631</text:p></table:table-cell>
        <table:table-cell><text:p>PAS</text:p></table:table-cell>
        <table:table-cell><text:p>PAIE MENSUELLE AGENT A</text:p></table:table-cell>
        <table:table-cell><text:p>233,00 €</text:p></table:table-cell>
        <table:table-cell><text:p></text:p></table:table-cell>
      </table:table-row>
      <table:table-row>
        <table:table-cell><text:p>9999</text:p></table:table-cell>
        <table:table-cell><text:p>NOVEMBRE</text:p></table:table-cell>
        <table:table-cell><text:p>26/11/26</text:p></table:table-cell>
        <table:table-cell><text:p>701</text:p></table:table-cell>
        <table:table-cell><text:p>Traitement</text:p></table:table-cell>
        <table:table-cell><text:p>PAIE MENSUELLE AGENT A</text:p></table:table-cell>
        <table:table-cell><text:p></text:p></table:table-cell>
        <table:table-cell><text:p>3 548,50 €</text:p></table:table-cell>
      </table:table-row>
    </table:table>
    <table:table table:name="JOURNALEXT">
      <table:table-row>
        <table:table-cell><text:p>N° OP</text:p></table:table-cell>
        <table:table-cell><text:p>PERIODE</text:p></table:table-cell>
        <table:table-cell><text:p>DATE</text:p></table:table-cell>
        <table:table-cell><text:p>N° CPT</text:p></table:table-cell>
        <table:table-cell><text:p>COMMENTAIRES</text:p></table:table-cell>
        <table:table-cell><text:p>DEBIT</text:p></table:table-cell>
        <table:table-cell><text:p>CREDIT</text:p></table:table-cell>
        <table:table-cell><text:p>MOYEN PMNT</text:p></table:table-cell>
      </table:table-row>
      <table:table-row>
        <table:table-cell><text:p>1</text:p></table:table-cell>
        <table:table-cell><text:p>JANVIER</text:p></table:table-cell>
        <table:table-cell><text:p>10/01/26</text:p></table:table-cell>
        <table:table-cell><text:p>6061</text:p></table:table-cell>
        <table:table-cell><text:p>INTERMARCHE – Courses alimentaires</text:p></table:table-cell>
        <table:table-cell><text:p>65,40 €</text:p></table:table-cell>
        <table:table-cell><text:p></text:p></table:table-cell>
        <table:table-cell><text:p>CBL</text:p></table:table-cell>
      </table:table-row>
      <table:table-row>
        <table:table-cell><text:p>2</text:p></table:table-cell>
        <table:table-cell><text:p>JANVIER</text:p></table:table-cell>
        <table:table-cell><text:p>15/01/26</text:p></table:table-cell>
        <table:table-cell><text:p>531</text:p></table:table-cell>
        <table:table-cell><text:p>DAB – Retrait espèces</text:p></table:table-cell>
        <table:table-cell><text:p>50,00 €</text:p></table:table-cell>
        <table:table-cell><text:p></text:p></table:table-cell>
        <table:table-cell><text:p>CBR</text:p></table:table-cell>
      </table:table-row>
    </table:table>
  </office:spreadsheet></office:body>
</office:document-content>
"""
        with zipfile.ZipFile(chemin_ods, "w") as zf:
            zf.writestr("content.xml", content_xml)
        return chemin_xml, chemin_ods

    def test_mode_personnalise_1_a_12_mois_et_defi(self):
        """Vérifie le mode personnalisé (XML + ODS) sur 1 mois, 12 mois et avec Défi d'audit."""
        from modules.banque.banques_data import calculer_etat_concordance_bancaire

        with tempfile.TemporaryDirectory() as tmpdir:
            chemin_xml, chemin_ods = self._creer_sources_perso_temporaires(tmpdir)
            chemin_json = os.path.join(tmpdir, "profil_debug_perso.json")

            # 0) Compiler XML + ODS en un fichier unique portable .json
            ok_build, msg_build, out_json = construire_fichier_profil_perso(
                chemin_ref_xml=chemin_xml,
                chemin_ods=chemin_ods,
                chemin_sortie=chemin_json,
                annee=2027,
            )
            self.assertTrue(ok_build, msg_build)
            self.assertEqual(out_json, chemin_json)
            ok_load, msg_load, prof_lu = charger_fichier_profil_perso(chemin_json, annee=2027)
            self.assertTrue(ok_load, msg_load)
            self.assertTrue(prof_lu["ods_utilise"])

            # 1) Période 1 mois propre depuis le fichier unique .json
            ok1, msg1, res1 = initialiser_base_test_realiste(
                mois_debut=1,
                mois_fin=1,
                nb_erreurs=0,
                annee=2027,
                mode="personnalise",
                chemin_profil_json=chemin_json,
            )
            self.assertTrue(ok1, msg1)
            self.assertEqual(res1["mode"], "personnalise")
            self.assertTrue(res1["ods_utilise"])
            bilan1 = calculer_bilan(annee=2027, date_debut="01/01/2027", date_fin="31/12/2027")
            self.assertTrue(bilan1["controle"]["est_boucle"])
            conc1 = calculer_etat_concordance_bancaire(res1["id_compte_banque"], annee=2027)
            self.assertAlmostEqual(conc1["ecart"], 0.0, places=2)
            self.assertTrue(conc1["est_conforme"])
            # Taxe Foncière (octobre uniquement) absente en janvier
            conn_chk = bdd.get_connection()
            try:
                nb_tf_m1 = conn_chk.execute(
                    "SELECT COUNT(*) AS n FROM mouvements m JOIN operations o ON o.id_op = m.id_op WHERE o.annee = 2027 AND m.id_compte = '63520';"
                ).fetchone()["n"]
                self.assertEqual(nb_tf_m1, 0)
            finally:
                conn_chk.close()

            # 2) Période complète 12 mois propre (bilan bouclé + concordance 0.00 €)
            ok12_clean, msg12_clean, res12_clean = initialiser_base_test_realiste(
                mois_debut=1,
                mois_fin=12,
                nb_erreurs=0,
                annee=2027,
                mode="personnalise",
                chemin_profil_json=chemin_json,
            )
            self.assertTrue(ok12_clean, msg12_clean)
            self.assertEqual(res12_clean["mois_fin"], 12)
            bilan12 = calculer_bilan(annee=2027, date_debut="01/01/2027", date_fin="31/12/2027")
            self.assertTrue(bilan12["controle"]["est_boucle"])
            conc12_clean = calculer_etat_concordance_bancaire(res12_clean["id_compte_banque"], annee=2027)
            self.assertAlmostEqual(conc12_clean["ecart"], 0.0, places=2)
            self.assertTrue(conc12_clean["est_conforme"])
            # Taxe Foncière générée 1 seule fois (en octobre) sur 12 mois
            conn_chk2 = bdd.get_connection()
            try:
                nb_tf_m12 = conn_chk2.execute(
                    "SELECT COUNT(*) AS n FROM mouvements m JOIN operations o ON o.id_op = m.id_op WHERE o.annee = 2027 AND m.id_compte = '63520';"
                ).fetchone()["n"]
                self.assertEqual(nb_tf_m12, 1)
            finally:
                conn_chk2.close()

            # 3) Période complète 12 mois + Défi d'audit 10 erreurs (5 contrôles + 5 silencieuses)
            ok12, msg12, res12 = initialiser_base_test_realiste(
                mois_debut=1,
                mois_fin=12,
                nb_erreurs=10,
                nb_erreurs_silencieuses=5,
                annee=2027,
                mode="personnalise",
                chemin_profil_json=chemin_json,
            )
            self.assertTrue(ok12, msg12)
            self.assertEqual(res12["mois_fin"], 12)
            self.assertEqual(res12["nb_erreurs_defi"], 10)
            conc12 = calculer_etat_concordance_bancaire(res12["id_compte_banque"], annee=2027)
            self.assertAlmostEqual(conc12["ecart"], 0.0, places=2)
            self.assertTrue(conc12["est_conforme"])
            defi12 = evaluer_defi_anomalies(2027)
            self.assertTrue(defi12["actif"])
            self.assertEqual(defi12["total"], 10)

            # 4) Refus propre si le fichier JSON est introuvable
            ok_ko, _, _ = initialiser_base_test_realiste(
                mois_debut=1,
                mois_fin=3,
                nb_erreurs=0,
                annee=2027,
                mode="personnalise",
                chemin_profil_json=os.path.join(tmpdir, "inexistant.json"),
            )
            self.assertFalse(ok_ko)


if __name__ == "__main__":
    unittest.main()
