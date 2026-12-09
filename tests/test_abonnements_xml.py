"""Tests unitaires pour l'import XML d'échéanciers pluriannuels (abonnements_plan_pluriannuel)."""

import os
from datetime import date
from decimal import Decimal

import core.bdd as bdd
import core.session as session
from modules.comptabilite.abonnements_data import (
    analyser_xml_echeancier,
    comptabiliser_echeance,
    importer_echeancier_xml,
    lister_abonnements,
    lister_echeances_abonnement,
    obtenir_lignes_echeance,
    obtenir_premier_exercice_non_cloture,
    supprimer_abonnement,
    synchroniser_echeances_exercice,
)
from modules.comptabilite.journal_data import (
    creer_operation_vide,
    enregistrer_mouvements_operation,
)
from modules.exercices.exercice_data import initialiser_nouvel_exercice_contexte
from modules.liasse.liasse_builder import _extraire_echeances_emprunts_16
from tests.base_test import BaseComptaTestCase


class TestAbonnementsXml(BaseComptaTestCase):
    """Vérifie le pipeline XML -> abonnements_plan_pluriannuel -> échéancier multi-exercices."""

    def setUp(self):
        super().setUp()
        # Ajoute les comptes d'emprunt utilisés dans les tests sur l'exercice 2026
        with bdd.connexion_bdd() as conn:
            cur = conn.cursor()
            for cpt, lib, cl, sens in (
                ("16412", "Emprunt immobilier BNP", 1, "C"),
                ("66110", "Intérêts sur emprunt", 6, "D"),
                ("66120", "Assurance sur emprunt", 6, "D"),
                ("51210", "Banque BNP", 5, "D"),
            ):
                cur.execute(
                    """
                    INSERT OR IGNORE INTO plan_de_comptes
                    (id_compte, annee, libelle, compte_parent, classe_pcg, est_racine, sens_naturel)
                    VALUES (?, 2026, ?, NULL, ?, 0, ?);
                    """,
                    (cpt, lib, cl, sens),
                )
            conn.commit()

    def _ecrire_xml(self, nom: str, contenu: str) -> str:
        chemin = os.path.join(self.temp_dir, nom)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(contenu)
        return chemin

    def _xml_pret_exemple(self) -> str:
        return """<?xml version="1.0" encoding="UTF-8"?>
<echeancier version="1">
    <parametres>
        <libelle>Emprunt immobilier BNP</libelle>
        <date_debut>05/11/2025</date_debut>
        <date_fin>05/02/2028</date_fin>
        <jour_prelevement>5</jour_prelevement>
        <moyen_paiement>Prélèvement</moyen_paiement>
        <partenaire>BNP</partenaire>
    </parametres>
    <comptes>
        <compte alias="capital" numero="16412" />
        <compte alias="interets" numero="66110" />
        <compte alias="assurance" numero="66120" />
        <compte alias="banque" numero="51210" />
    </comptes>
    <echeances>
        <!-- Antérieures au premier exercice non clôturé (2026) : doivent être ignorées -->
        <echeance numero="1" date="05/11/2025">
            <ligne compte="capital" debit="300.00" />
            <ligne compte="interets" debit="400.00" />
            <ligne compte="assurance" debit="50.00" />
            <ligne compte="banque" credit="750.00" />
        </echeance>
        <echeance numero="2" date="05/12/2025">
            <ligne compte="capital" debit="301.00" />
            <ligne compte="interets" debit="399.00" />
            <ligne compte="assurance" debit="50.00" />
            <ligne compte="banque" credit="750.00" />
        </echeance>
        <!-- Exercice 2026 (ouvert) -->
        <echeance numero="3" date="05/01/2026">
            <ligne compte="capital" debit="323.23" />
            <ligne compte="interets" debit="376.53" />
            <ligne compte="assurance" debit="50.14" />
            <ligne compte="banque" credit="749.90" />
        </echeance>
        <echeance numero="4" date="05/02/2026">
            <ligne compte="capital" debit="324.19" />
            <ligne compte="interets" debit="375.57" />
            <ligne compte="assurance" debit="50.14" />
            <ligne compte="banque" credit="749.90" />
        </echeance>
        <!-- Exercice 2027 (futur non encore créé en BDD) -->
        <echeance numero="5" date="05/01/2027">
            <ligne compte="capital" debit="350.00" />
            <ligne compte="interets" debit="349.76" />
            <ligne compte="assurance" debit="50.14" />
            <ligne compte="banque" credit="749.90" />
        </echeance>
        <echeance numero="6" date="05/02/2027">
            <ligne compte="capital" debit="351.04" />
            <ligne compte="interets" debit="348.72" />
            <ligne compte="assurance" debit="50.14" />
            <ligne compte="banque" credit="749.90" />
        </echeance>
        <!-- Exercice 2028 (futur avec changement de palier et compte direct) -->
        <echeance numero="7" date="05/01/2028" libelle="Palier 2 BNP (01/2028)">
            <ligne compte="16412" debit="680.41" />
            <ligne compte="66110" debit="235.35" />
            <ligne compte="66120" debit="50.14" />
            <ligne compte="51210" credit="965.90" />
        </echeance>
    </echeances>
</echeancier>
"""

    def test_filtrage_premier_exercice_non_cloture_et_remplissage_auto_exercices_suivants(
        self,
    ):
        # Crée un exercice 2025 clôturé : le premier exercice non clôturé reste 2026
        with bdd.connexion_bdd() as conn:
            conn.execute(
                "INSERT INTO exercices (annee, est_cloture) VALUES (2025, 1);"
            )
            conn.commit()

        self.assertEqual(obtenir_premier_exercice_non_cloture(), 2026)

        chemin = self._ecrire_xml("pret_bnp.xml", self._xml_pret_exemple())
        ok_an, msg_an, resume = analyser_xml_echeancier(chemin, annee_plan=2026)
        self.assertTrue(ok_an, msg_an)
        self.assertEqual(resume["nb_total_xml"], 7)
        self.assertEqual(resume["nb_ignorees"], 2)  # nov/dec 2025 ignorés
        self.assertEqual(resume["nb_retenues"], 5)  # 2026, 2027, 2028
        self.assertEqual(resume["premier_exercice_ouvert"], 2026)

        # Import en BDD
        ok_imp, msg_imp, id_abo = importer_echeancier_xml(chemin, annee=2026)
        self.assertTrue(ok_imp, msg_imp)
        self.assertIsNotNone(id_abo)

        # Vérifie que le partenaire 'BNP' a été créé et rattaché
        abos = lister_abonnements(annee=2026)
        abo = next(a for a in abos if a["id_abonnement"] == id_abo)
        self.assertEqual(abo["nom_partenaire"], "BNP")
        self.assertEqual(abo["nb_plan_pluriannuel"], 5)
        self.assertEqual(abo["plan_annee_min"], 2026)
        self.assertEqual(abo["plan_annee_max"], 2028)

        # Vérifie les 2 échéances générées immédiatement sur 2026
        ech_2026 = lister_echeances_abonnement(id_abo, annee=2026)
        self.assertEqual(len(ech_2026), 2)
        lignes_jan_2026 = obtenir_lignes_echeance(ech_2026[0]["id_echeance"])
        cap_jan_2026 = next(l["debit"] for l in lignes_jan_2026 if l["id_compte"] == "16412")
        self.assertAlmostEqual(cap_jan_2026, 323.23, places=2)

        # Aucune échéance générée sur 2025 (clôturé / antérieur)
        self.assertEqual(len(lister_echeances_abonnement(id_abo, annee=2025)), 0)

        # Ouverture de l'exercice 2027 -> remplissage automatique depuis le plan pluriannuel
        ok_cl, msg_cl = initialiser_nouvel_exercice_contexte(2027, 2026)
        self.assertTrue(ok_cl, msg_cl)
        nb_gen_2027 = synchroniser_echeances_exercice(2027)
        self.assertEqual(nb_gen_2027, 2)

        ech_2027 = lister_echeances_abonnement(id_abo, annee=2027)
        self.assertEqual(len(ech_2027), 2)
        lignes_fev_2027 = obtenir_lignes_echeance(ech_2027[1]["id_echeance"])
        cap_fev_2027 = next(l["debit"] for l in lignes_fev_2027 if l["id_compte"] == "16412")
        int_fev_2027 = next(l["debit"] for l in lignes_fev_2027 if l["id_compte"] == "66110")
        self.assertAlmostEqual(cap_fev_2027, 351.04, places=2)
        self.assertAlmostEqual(int_fev_2027, 348.72, places=2)

        # Ouverture de 2028 -> palier 2 à 965.90 € et libellé personnalisé
        ok_cl2, msg_cl2 = initialiser_nouvel_exercice_contexte(2028, 2027)
        self.assertTrue(ok_cl2, msg_cl2)
        nb_gen_2028 = synchroniser_echeances_exercice(2028)
        self.assertEqual(nb_gen_2028, 1)
        ech_2028 = lister_echeances_abonnement(id_abo, annee=2028)
        self.assertEqual(ech_2028[0]["libelle"], "Palier 2 BNP (01/2028)")
        self.assertAlmostEqual(ech_2028[0]["montant"], 965.90, places=2)

    def test_reimport_renegociation_preserve_echeances_comptabilisees(self):
        chemin = self._ecrire_xml("pret_v1.xml", self._xml_pret_exemple())
        ok, msg, id_abo = importer_echeancier_xml(chemin, annee=2026)
        self.assertTrue(ok, msg)

        # Comptabilise janvier 2026
        ech_2026 = lister_echeances_abonnement(id_abo, annee=2026)
        ok_c, msg_c, id_op = comptabiliser_echeance(ech_2026[0]["id_echeance"])
        self.assertTrue(ok_c, msg_c)
        self.assertIsNotNone(id_op)

        # Réimport d'un nouveau XML (taux renégocié : février 2026 passe à 700.00 €)
        xml_v2 = """<?xml version="1.0" encoding="UTF-8"?>
<echeancier version="1">
    <parametres>
        <libelle>Emprunt BNP renégocié</libelle>
    </parametres>
    <echeances>
        <echeance date="05/01/2026">
            <ligne compte="16412" debit="600.00" />
            <ligne compte="51210" credit="600.00" />
        </echeance>
        <echeance date="05/02/2026">
            <ligne compte="16412" debit="500.00" />
            <ligne compte="66110" debit="200.00" />
            <ligne compte="51210" credit="700.00" />
        </echeance>
    </echeances>
</echeancier>
"""
        chemin_v2 = self._ecrire_xml("pret_v2.xml", xml_v2)
        ok2, msg2, id_abo2 = importer_echeancier_xml(
            chemin_v2, id_abonnement_cible=id_abo, annee=2026
        )
        self.assertTrue(ok2, msg2)
        self.assertEqual(id_abo2, id_abo)

        ech_apres = lister_echeances_abonnement(id_abo, annee=2026)
        self.assertEqual(len(ech_apres), 2)
        # Janvier 2026 (COMPTABILISEE) intacte à 749.90 €
        self.assertEqual(ech_apres[0]["statut"], "COMPTABILISEE")
        self.assertAlmostEqual(ech_apres[0]["montant"], 749.90, places=2)
        # Février 2026 (A_VENIR) mise à jour à 700.00 €
        self.assertEqual(ech_apres[1]["statut"], "A_VENIR")
        self.assertAlmostEqual(ech_apres[1]["montant"], 700.00, places=2)

    def test_rejets_validation_xml(self):
        # 1. Échéance déséquilibrée
        xml_deseq = """<?xml version="1.0" encoding="UTF-8"?>
<echeancier version="1">
    <parametres><libelle>Test</libelle></parametres>
    <echeances>
        <echeance date="05/01/2026">
            <ligne compte="16412" debit="100.00" />
            <ligne compte="51210" credit="99.00" />
        </echeance>
    </echeances>
</echeancier>
"""
        ok, msg, _ = analyser_xml_echeancier(self._ecrire_xml("deseq.xml", xml_deseq), 2026)
        self.assertFalse(ok)
        self.assertIn("déséquilibrée", msg)

        # 2. Compte inexistant dans le plan comptable
        xml_cpt = """<?xml version="1.0" encoding="UTF-8"?>
<echeancier version="1">
    <parametres><libelle>Test</libelle></parametres>
    <echeances>
        <echeance date="05/01/2026">
            <ligne compte="16999" debit="100.00" />
            <ligne compte="51210" credit="100.00" />
        </echeance>
    </echeances>
</echeancier>
"""
        ok, msg, _ = analyser_xml_echeancier(self._ecrire_xml("cpt.xml", xml_cpt), 2026)
        self.assertFalse(ok)
        self.assertIn("16999", msg)

        # 3. Doublon de mois
        xml_dup = """<?xml version="1.0" encoding="UTF-8"?>
<echeancier version="1">
    <parametres><libelle>Test</libelle></parametres>
    <echeances>
        <echeance date="05/01/2026">
            <ligne compte="16412" debit="100.00" />
            <ligne compte="51210" credit="100.00" />
        </echeance>
        <echeance date="15/01/2026">
            <ligne compte="16412" debit="100.00" />
            <ligne compte="51210" credit="100.00" />
        </echeance>
    </echeances>
</echeancier>
"""
        ok, msg, _ = analyser_xml_echeancier(self._ecrire_xml("dup.xml", xml_dup), 2026)
        self.assertFalse(ok)
        self.assertIn("Doublon", msg)

    def test_liasse_ventilation_emprunt_depuis_plan_pluriannuel_et_cascade_suppression(self):
        chemin = self._ecrire_xml("pret_liasse.xml", self._xml_pret_exemple())
        ok, msg, id_abo = importer_echeancier_xml(chemin, annee=2026)
        self.assertTrue(ok, msg)

        # Enregistre un solde créditeur de 10 000 € sur 16412 en 2026 (sans créer 2027)
        ok_op, msg_op, id_op = creer_operation_vide(2026, "01/01/2026", "AN Emprunt BNP")
        self.assertTrue(ok_op, msg_op)
        ok_mvt, msg_mvt = enregistrer_mouvements_operation(
            id_op,
            [
                ("51210", 10000.00, 0.0),
                ("16412", 0.0, 10000.00),
            ],
        )
        self.assertTrue(ok_mvt, msg_mvt)

        # Au 31/12/2026, les 2 échéances 2027 (350.00 + 351.04 = 701.04 €) sont dans abonnements_plan_pluriannuel
        emprunts = _extraire_echeances_emprunts_16(2026, date(2026, 12, 31))
        self.assertEqual(len(emprunts), 1)
        self.assertEqual(emprunts[0]["id_compte"], "16412")
        self.assertEqual(emprunts[0]["moins_1an"], Decimal("701.04"))
        self.assertEqual(emprunts[0]["plus_1an"], Decimal("9298.96"))

        # Suppression de l'abonnement -> cascade sur abonnements_plan_pluriannuel
        ok_sup, msg_sup = supprimer_abonnement(id_abo)
        self.assertTrue(ok_sup, msg_sup)
        with bdd.connexion_bdd() as conn:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM abonnements_plan_pluriannuel WHERE id_abonnement = ?;",
                (id_abo,),
            ).fetchone()[0]
        self.assertEqual(cnt, 0)
