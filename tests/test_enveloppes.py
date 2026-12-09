import os
import shutil
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import core.bdd as bdd
import modules.analyse.controles_compta_data as controles_data
import modules.banque.enveloppes_data as env_data
from tests.base_test import BaseComptaTestCase


class TestEnveloppesLivret(BaseComptaTestCase):
    """Tests unitaires des Enveloppes Livret & Rapatriements (Menu 1.1.3 — écran ENV)."""

    def _inserer_piece(self, annee: int, num_piece: int, date_op: str, libelle: str, lignes: list[tuple[str, float, float]]):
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
            conn.commit()

    def test_calcul_enveloppes_option2_rapatriement_multiligne_et_retour(self):
        """Vérifie le calcul non plafonné, l'écriture multi-lignes, le retour après avoir et l'alerte TDB."""
        self.inserer_compte_test("51210", "CCJ BNP", sens_naturel="D")
        self.inserer_compte_test("51770", "Epargne Impôts", sens_naturel="D")
        self.inserer_compte_test("51730", "Epargne Vêtements", sens_naturel="D")
        self.inserer_compte_test("63510", "Taxe foncière", sens_naturel="D")
        self.inserer_compte_test("64510", "Vêtements", sens_naturel="D")

        xml_tmp = os.path.join(self.temp_dir, "enveloppes_test.xml")
        with open(xml_tmp, "w", encoding="utf-8") as f:
            f.write(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<enveloppes_livret compte_courant="51210" seuil_alerte="100">\n'
                '    <enveloppe compte="51730" charges="645" libelle="Vêtements" actif="1" />\n'
                '    <enveloppe compte="51770" charges="63" libelle="Impôts &amp; taxes" actif="1" />\n'
                '</enveloppes_livret>\n'
            )

        # Provisions mensuelles initiales : 51770 = +500 €, 51730 = +80 €
        self._inserer_piece(
            2026,
            1,
            "05/01/2026",
            "Provision livret",
            [("51770", 500.0, 0.0), ("51730", 80.0, 0.0), ("51210", 0.0, 580.0)],
        )

        # Paiement taxe foncière 300 € (couverte) + vêtements 110 € (dépasse les 80 € -> Option 2 : -30 €)
        self._inserer_piece(
            2026, 2, "10/02/2026", "Taxe foncière", [("63510", 300.0, 0.0), ("51210", 0.0, 300.0)]
        )
        self._inserer_piece(
            2026, 3, "12/02/2026", "Achat manteau", [("64510", 110.0, 0.0), ("51210", 0.0, 110.0)]
        )

        with patch.object(env_data, "CONFIG_ENVELOPPES_PATH", xml_tmp):
            etat = env_data.calculer_etat_enveloppes(annee=2026, chemin_xml=xml_tmp)
            self.assertTrue(etat["seuil_depasse"])
            self.assertEqual(etat["total_net"], Decimal("410.00"))

            par_cpt = {l["compte"]: l for l in etat["lignes"]}
            self.assertEqual(par_cpt["51770"]["a_transferer"], Decimal("300.00"))
            self.assertEqual(par_cpt["51770"]["statut"], "A_RAPATRIER")
            self.assertEqual(par_cpt["51730"]["a_transferer"], Decimal("110.00"))
            self.assertEqual(par_cpt["51730"]["solde_apres"], Decimal("-30.00"))
            self.assertEqual(par_cpt["51730"]["statut"], "DEPASSEMENT")

            # Contrôle Tableau de bord : doit déclencher l'alerte (410 >= 100)
            alertes_avant = controles_data.executer_controles_comptables(
                annee=2026,
                date_ref=date(2026, 2, 15),
                config_controles=[{"id": "rapatriement_enveloppes_livret", "actif": True, "params": {}}],
            )
            self.assertEqual(len(alertes_avant), 1)
            self.assertIn("410.00", alertes_avant[0]["detail"])

            # Génération de l'écriture multi-lignes équilibrée
            ok_gen, msg_gen, info = env_data.generer_ecriture_rapatriement_enveloppes(
                lignes_selectionnees=[par_cpt["51770"], par_cpt["51730"]],
                date_op="15/02/2026",
                annee=2026,
                chemin_xml=xml_tmp,
            )
            self.assertTrue(ok_gen, msg_gen)
            self.assertEqual(info["total_net"], Decimal("410.00"))

            with bdd.connexion_bdd() as conn:
                mvts = conn.execute(
                    "SELECT id_compte, debit, credit FROM mouvements WHERE id_op = ? ORDER BY id_mouvement;",
                    (info["id_op"],),
                ).fetchall()
            self.assertEqual([(m["id_compte"], m["debit"], m["credit"]) for m in mvts], [
                ("51210", 410.0, 0.0),
                ("51770", 0.0, 300.0),
                ("51730", 0.0, 110.0),
            ])

            # Après rapatriement : tout est à 0,00 € et l'alerte TDB disparaît
            etat_apres = env_data.calculer_etat_enveloppes(annee=2026, chemin_xml=xml_tmp)
            self.assertEqual(etat_apres["total_net"], Decimal("0.00"))
            self.assertFalse(etat_apres["seuil_depasse"])
            alertes_apres = controles_data.executer_controles_comptables(
                annee=2026,
                date_ref=date(2026, 2, 15),
                config_controles=[{"id": "rapatriement_enveloppes_livret", "actif": True, "params": {}}],
            )
            self.assertEqual(alertes_apres, [])

            # Cas retour / remboursement : avoir de 50 € sur 64510 -> a_transferer = -50 € -> retour vers livret
            self._inserer_piece(
                2026, 5, "20/02/2026", "Retour manteau", [("51210", 50.0, 0.0), ("64510", 0.0, 50.0)]
            )
            etat_ret = env_data.calculer_etat_enveloppes(annee=2026, chemin_xml=xml_tmp)
            par_cpt_ret = {l["compte"]: l for l in etat_ret["lignes"]}
            self.assertEqual(par_cpt_ret["51730"]["a_transferer"], Decimal("-50.00"))
            self.assertEqual(par_cpt_ret["51730"]["statut"], "A_REVERSER")

            ok_r, msg_r, _ = env_data.generer_ecriture_rapatriement_enveloppes(
                lignes_selectionnees=[par_cpt_ret["51730"]],
                date_op="21/02/2026",
                annee=2026,
                chemin_xml=xml_tmp,
            )
            self.assertTrue(ok_r, msg_r)
            etat_final = env_data.calculer_etat_enveloppes(annee=2026, chemin_xml=xml_tmp)
            self.assertEqual(etat_final["total_net"], Decimal("0.00"))

    def test_crud_config_enveloppes_xml_preserve_commentaires(self):
        """Vérifie l'ajout, la modification, la suppression et les paramètres dans enveloppes_livret.xml."""
        xml_tmp = os.path.join(self.temp_dir, "env_crud.xml")
        shutil.copyfile(env_data.CONFIG_ENVELOPPES_PATH, xml_tmp)

        cfg0 = env_data.charger_config_enveloppes_xml(xml_tmp)
        nb0 = len(cfg0["enveloppes"])

        ok_p, msg_p = env_data.maj_parametres_enveloppes_xml("51210", "250", chemin_xml=xml_tmp)
        self.assertTrue(ok_p, msg_p)
        self.assertEqual(
            env_data.charger_config_enveloppes_xml(xml_tmp)["seuil_alerte"],
            Decimal("250.00"),
        )

        ok_a, msg_a = env_data.ajouter_ou_maj_enveloppe_xml(
            "51799", "Divers livret", ["62"], ["62600"], chemin_xml=xml_tmp
        )
        self.assertTrue(ok_a, msg_a)
        cfg1 = env_data.charger_config_enveloppes_xml(xml_tmp)
        self.assertEqual(len(cfg1["enveloppes"]), nb0 + 1)

        ok_d, msg_d = env_data.supprimer_enveloppe_xml(nb0, chemin_xml=xml_tmp)
        self.assertTrue(ok_d, msg_d)
        self.assertEqual(len(env_data.charger_config_enveloppes_xml(xml_tmp)["enveloppes"]), nb0)

        with open(xml_tmp, "r", encoding="utf-8") as f:
            self.assertIn("GUIDE DE PERSONNALISATION DES BALISES XML", f.read())
