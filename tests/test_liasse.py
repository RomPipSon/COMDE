# ==============================================================================
# FICHIER : tests/test_liasse.py
# RÔLE    : Tests de non-régression du module Liasse PDF 1.4 pur, des ratios XML,
#           des échéanciers de prêts (16*), du prérequis bancaire Option B et de
#           la génération automatique à la clôture.
# ==============================================================================
import os
import re
import tempfile
import unittest
import zlib
from decimal import Decimal

import core.bdd as bdd
import core.session as session
from modules.banque.banques_data import (
    creer_ou_maj_compte_bancaire,
    enregistrer_controle_bancaire,
)
from modules.comptabilite.abonnements_data import creer_abonnement
from modules.comptabilite.immobilisations_data import creer_immobilisation
from modules.comptabilite.journal_data import (
    creer_operation_vide,
    definir_type_operation,
    enregistrer_mouvements_operation,
)
from modules.exercices.cloture_data import (
    executer_cloture_definitive,
    verifier_prerequis_cloture,
)
from modules.exercices.exercice_data import initialiser_nouvel_exercice_contexte
from modules.liasse.liasse_builder import (
    FILIGRANE_INTERMEDIAIRE,
    PROFILS_LIASSE,
    _extraire_echeances_emprunts_16,
    _purger_liasses_intermediaires,
    calculer_bornes_fin_de_mois,
    generer_liasse_pdf,
    verifier_integrite_liasse_cloture,
)
from modules.liasse.pdf_core import (
    PDFDocument,
    charger_image,
    charger_image_png,
    decouper_texte_lignes,
    encoder_chaine_pdf,
    largeur_texte_mm,
)
from modules.liasse.ratios_data import (
    calculer_ratios_financiers,
    charger_config_ratios_xml,
    evaluer_formule_ratio,
)
from tests.base_test import BaseComptaTestCase


def _ajouter_op(date_op: str, libelle: str, lignes: list[tuple], type_op: str = "COURANTE") -> int:
    """Helper de test : crée une pièce et ses mouvements."""
    annee = session.obtenir_exercice_actif()
    ok, msg, id_op = creer_operation_vide(annee, date_op, libelle)
    if not ok:
        raise AssertionError(f"creer_operation_vide a échoué : {msg}")
    ok_m, msg_m = enregistrer_mouvements_operation(id_op, lignes)
    if not ok_m:
        raise AssertionError(f"enregistrer_mouvements_operation a échoué : {msg_m}")
    if type_op != "COURANTE":
        definir_type_operation(id_op, type_op)
    return id_op


def _decompresser_flux_pdf(pdf_bytes: bytes) -> bytes:
    """Extrait et décompresse tous les flux zlib d'un fichier PDF pour inspection."""
    flux_total = bytearray()
    for m in re.finditer(rb"stream\n(.*?)\nendstream", pdf_bytes, flags=re.DOTALL):
        try:
            flux_total.extend(zlib.decompress(m.group(1)))
            flux_total.extend(b"\n")
        except zlib.error:
            pass
    return bytes(flux_total)


class TestLiassePDF(BaseComptaTestCase):
    """Tests complets du noyau PDF 1.4, des ratios XML et de l'orchestrateur de liasse."""

    def test_pdf_core_structure_accents_signets_et_orientation(self):
        """Vérifie la structure PDF 1.4 (xref, zlib, cp1252, €, Outlines, Paysage)."""
        doc = PDFDocument(titre="Test Liasse Édition €", auteur="COMDE")
        p1 = doc.nouvelle_page(paysage=False)
        p1.dessiner_filigrane("FILIGRANE TEST")
        p1.dessiner_texte(15, 25, "Écriture (test) \\ 1 234,56 € ★ → ≤ —", police="HB", taille_pt=10)
        doc.ajouter_signet("Section 1", 0, y_mm=20)

        p2 = doc.nouvelle_page(paysage=True)
        p2.dessiner_rectangle(15, 20, 100, 12, remplissage=(0.9, 0.9, 0.9), bordure=(0.2, 0.2, 0.2))
        doc.ajouter_signet("Section 2 Paysage", 1, y_mm=20)

        raw = doc.construire_bytes()
        self.assertTrue(raw.startswith(b"%PDF-1.4\n"))
        self.assertIn(b"xref\n", raw)
        self.assertIn(b"trailer\n", raw)
        self.assertIn(b"startxref\n", raw)
        self.assertTrue(raw.endswith(b"%%EOF\n"))
        self.assertIn(b"/Outlines", raw)
        self.assertIn(b"/FlateDecode", raw)
        # Vérification des MediaBox Portrait et Paysage
        self.assertIn(b"/MediaBox [0 0 595.28 841.89]", raw)
        self.assertIn(b"/MediaBox [0 0 841.89 595.28]", raw)

        # Encodage cp1252 + échappement parenthèses & antislash + largeur AFM
        enc = encoder_chaine_pdf("Test (é) \\ €")
        self.assertIn(b"\\(", enc)
        self.assertIn(b"\\)", enc)
        self.assertIn(b"\\\\", enc)
        self.assertIn(b"\x80", enc)  # Symbole € en cp1252
        self.assertGreater(largeur_texte_mm("1 234,56 €", "HB", 9.0), 10.0)
        lignes = decouper_texte_lignes("Un libellé comptable particulièrement long à découper", 30.0)
        self.assertGreaterEqual(len(lignes), 2)

    def test_ratios_xml_et_evaluateur_ast(self):
        """Vérifie le chargement de analyse_ratios.xml, les calculs AST et la division par zéro."""
        cfg = charger_config_ratios_xml()
        self.assertEqual(cfg["id"], "analyse_ratios")
        self.assertGreaterEqual(len(cfg["sections"]), 2)

        ctx = {
            "a": Decimal("300.00"),
            "b": Decimal("1000.00"),
            "zero": Decimal("0.00"),
        }
        self.assertEqual(evaluer_formule_ratio("a / b", ctx), Decimal("0.3"))
        self.assertIsNone(evaluer_formule_ratio("a / zero", ctx))
        with self.assertRaises(ValueError):
            evaluer_formule_ratio("__import__('os').system('ls')", ctx)

        res = calculer_ratios_financiers(
            2026,
            "01/01/2026",
            "31/03/2026",
            contexte_etats={
                "resultat_net": Decimal("500.00"),
                "total_produits": Decimal("2500.00"),
                "caf_brute": Decimal("600.00"),
                "produits_encaissables": Decimal("2500.00"),
                "remb_emprunts": Decimal("400.00"),
                "budget_realise": Decimal("1800.00"),
                "budget_prevu": Decimal("2000.00"),
                "total_capitaux_propres": Decimal("15000.00"),
                "total_passif": Decimal("20000.00"),
                "total_dettes": Decimal("5000.00"),
                "treso_nette": Decimal("4000.00"),
                "charges_decaissables": Decimal("2000.00"),
            },
        )
        self.assertGreater(res["nb_ok"], 0)

    def test_bornes_fin_de_mois_strict(self):
        """Vérifie que la fin de période coïncide toujours avec le dernier jour du mois."""
        self.assertEqual(calculer_bornes_fin_de_mois(2026, 2)[:2], ("01/01/2026", "28/02/2026"))
        self.assertEqual(calculer_bornes_fin_de_mois(2024, 2)[:2], ("01/01/2024", "29/02/2024"))
        self.assertEqual(calculer_bornes_fin_de_mois(2026, 4)[:2], ("01/01/2026", "30/04/2026"))
        self.assertEqual(calculer_bornes_fin_de_mois(2026, 12)[:2], ("01/01/2026", "31/12/2026"))
        with self.assertRaises(ValueError):
            calculer_bornes_fin_de_mois(2026, 13)

    def _creer_plan_minimal(self, annee: int):
        """Crée un plan de comptes minimal équilibré pour les tests de liasse."""
        comptes = [
            ("10100", "Capital / Patrimoine", "C"),
            ("12000", "Résultat bénéfice", "C"),
            ("12900", "Résultat perte", "D"),
            ("16400", "Emprunt travaux", "C"),
            ("21830", "Matériel informatique", "D"),
            ("28183", "Amort. matériel informatique", "C"),
            ("51210", "Banque principale", "D"),
            ("60600", "Achats courants", "D"),
            ("66100", "Intérêts d'emprunt", "D"),
            ("68100", "Dotations aux amortissements", "D"),
            ("70100", "Revenus principaux", "C"),
        ]
        for code, lib, sens in comptes:
            self.inserer_compte_test(code, lib, sens_naturel=sens, annee=annee)

    def test_liasse_intermediaire_emprunt_et_refus_cloture_si_ouvert(self):
        """Vérifie la génération intermédiaire (filigrane, emprunts 16* <1an/>1an) et le blocage mode clôture."""
        annee = session.obtenir_exercice_actif()
        self._creer_plan_minimal(annee)

        # Création d'un compte bancaire lié à 51210 (avec écriture NON rapprochée)
        ok_cb, msg_cb, _ = creer_ou_maj_compte_bancaire(
            "Banque Test", "Compte Courant", "FR7630006000011234567890189", ["51210"]
        )
        self.assertTrue(ok_cb, msg_cb)

        # Apport initial + emprunt 16400 de 12 000 € + revenu + charge
        _ajouter_op(
            f"01/01/{annee}",
            "Bilan ouverture",
            [("51210", 5000.0, 0.0), ("10100", 0.0, 5000.0)],
            type_op="OUVERTURE",
        )
        _ajouter_op(
            f"10/01/{annee}",
            "Déblocage prêt travaux",
            [("51210", 12000.0, 0.0), ("16400", 0.0, 12000.0)],
        )
        _ajouter_op(
            f"25/01/{annee}",
            "Salaire janvier",
            [("51210", 3000.0, 0.0), ("70100", 0.0, 3000.0)],
        )
        _ajouter_op(
            f"28/01/{annee}",
            "Courses janvier",
            [("60600", 450.0, 0.0), ("51210", 0.0, 450.0)],
        )

        # Échéancier de prêt multi-lignes (250 € capital + 30 € intérêts = 280 € / mois)
        ok_abo, msg_abo, _ = creer_abonnement(
            libelle="Prêt travaux",
            date_debut=f"01/01/{annee}",
            date_fin=f"31/12/{annee + 3}",
            jour_prelevement=15,
            montant=280.0,
            compte_debit="16400",
            compte_credit="51210",
            lignes=[
                {"id_compte": "16400", "debit": 250.0, "credit": 0.0},
                {"id_compte": "66100", "debit": 30.0, "credit": 0.0},
                {"id_compte": "51210", "debit": 0.0, "credit": 280.0},
            ],
        )
        self.assertTrue(ok_abo, msg_abo)

        # Immobilisation corporelle
        creer_immobilisation("Ordinateur pro", "21830", f"15/01/{annee}", 1200.0, 3)

        # Vérification de la ventilation <= 1 an / > 1 an de l'emprunt au 31/03
        _, _, dt_mars = calculer_bornes_fin_de_mois(annee, 3)
        emprunts = _extraire_echeances_emprunts_16(annee, dt_mars)
        self.assertEqual(len(emprunts), 1)
        self.assertEqual(emprunts[0]["id_compte"], "16400")
        self.assertTrue(emprunts[0]["a_echeancier"])
        self.assertEqual(emprunts[0]["moins_1an"], Decimal("3000.00"))  # 12 mois * 250 €
        self.assertEqual(emprunts[0]["plus_1an"], Decimal("9000.00"))   # 12 000 - 3 000

        # Mode clôture refusé tant que l'exercice n'est pas clôturé
        ok_refus, msg_refus, _ = generer_liasse_pdf(annee=annee, mois=12, est_cloture=True)
        self.assertFalse(ok_refus)
        self.assertIn("clôturé", msg_refus.lower())

        # Mode intermédiaire autorisé même avec écritures non rapprochées
        with tempfile.TemporaryDirectory() as tmpdir:
            chemin_pdf = os.path.join(tmpdir, "liasse_mars.pdf")
            ok, msg, meta = generer_liasse_pdf(
                annee=annee,
                mois=3,
                est_cloture=False,
                sections=PROFILS_LIASSE["complet"],
                chemin_sortie=chemin_pdf,
            )
            self.assertTrue(ok, msg)
            self.assertTrue(os.path.exists(chemin_pdf))
            self.assertGreaterEqual(meta["nb_pages"], 5)
            self.assertEqual(meta["date_fin"], f"31/03/{annee}")

            with open(chemin_pdf, "rb") as f:
                raw = f.read()
            self.assertTrue(raw.startswith(b"%PDF-1.4\n"))
            flux = _decompresser_flux_pdf(raw)
            self.assertIn(FILIGRANE_INTERMEDIAIRE.encode("cp1252"), flux)
            # Vérifie que les anomalies détectées (ex. concordance bancaire absente) remontent bien en Section 9
            if meta["nb_anomalies"] > 0:
                self.assertIn(b"(ANOMALIE)", flux)
                self.assertIn(b"anomalie\\(s\\) relev", flux)

    def test_prerequis_cloture_option_b_et_generation_auto_liasse_cloture(self):
        """Vérifie le blocage rapprochement (Option B), le déblocage par concordance et le PDF auto."""
        annee = session.obtenir_exercice_actif()
        self._creer_plan_minimal(annee)
        ok_init, msg_init = initialiser_nouvel_exercice_contexte(annee + 1, annee)
        self.assertTrue(ok_init, msg_init)

        ok_cb, msg_cb, id_cb = creer_ou_maj_compte_bancaire(
            "Banque Cloture", "CC Principal", "FR7630006000011234567890189", ["51210"]
        )
        self.assertTrue(ok_cb, msg_cb)

        _ajouter_op(
            f"15/06/{annee}",
            "Revenu annuel",
            [("51210", 1000.0, 0.0), ("70100", 0.0, 1000.0)],
        )

        # 1. Mouvement 51210 non rapproché et aucun contrôle concordance -> clôture bloquée
        ok_pre, errs = verifier_prerequis_cloture(annee)
        self.assertFalse(ok_pre)
        self.assertTrue(any("Rapprochement bancaire incomplet" in e for e in errs))

        # 2. Enregistrement d'un contrôle de concordance conforme (écart 0.00 €) -> Option B autorise !
        ok_ctrl, msg_ctrl, _ = enregistrer_controle_bancaire(
            id_cb, solde_releve=0.0, commentaire="Chèque fin décembre en transit", annee=annee
        )
        self.assertTrue(ok_ctrl, msg_ctrl)

        ok_pre2, errs2 = verifier_prerequis_cloture(annee)
        self.assertTrue(ok_pre2, f"Prérequis attendus OK : {errs2}")

        # 3. Clôture définitive -> génère automatiquement la liasse PDF sans filigrane
        ok_clo, msg_clo = executer_cloture_definitive(annee)
        self.assertTrue(ok_clo, msg_clo)
        self.assertIn(f"Liasse_Cloture_{annee}.pdf", msg_clo)

        # 4. Réédition possible en mode clôture sans filigrane
        with tempfile.TemporaryDirectory() as tmpdir:
            chemin_pdf = os.path.join(tmpdir, "liasse_cloture.pdf")
            ok_pdf, msg_pdf, meta = generer_liasse_pdf(
                annee=annee, mois=12, est_cloture=True, chemin_sortie=chemin_pdf
            )
            self.assertTrue(ok_pdf, msg_pdf)
            self.assertTrue(os.path.exists(chemin_pdf))
            with open(chemin_pdf, "rb") as f:
                flux = _decompresser_flux_pdf(f.read())
            self.assertNotIn(FILIGRANE_INTERMEDIAIRE.encode("cp1252"), flux)

    def test_page_de_garde_logo_png_et_parametres_gouvernance(self):
        """Vérifie le décodeur PNG pur (Logo.png + SMask), la persistance XML et la page de garde."""
        from core.parametres import (
            charger_parametres_locaux,
            enregistrer_parametres_locaux,
        )

        # 1. Décodage PNG RGBA du logo logiciel et JPEG synthétique pour le logo d'entité
        chemin_logo = os.path.join(bdd.BASE_DIR, "Asset", "Image", "Logo.png")
        img = charger_image_png(chemin_logo)
        self.assertIsNotNone(img)
        self.assertEqual(img["width"], 256)
        self.assertEqual(img["height"], 256)
        self.assertIsNotNone(img["alpha_zlib"])

        # En-tête JPEG minimal valide (SOI + SOF0 40x20 RGB + EOI) pour test /DCTDecode isolé
        jpeg_min = (
            b"\xff\xd8"
            b"\xff\xc0\x00\x11\x08\x00\x14\x00\x28\x03\x01\x11\x00\x02\x11\x00\x03\x11\x00"
            b"\xff\xd9"
        )
        annee = session.obtenir_exercice_actif()
        self._creer_plan_minimal(annee)

        with tempfile.TemporaryDirectory() as tmpdir:
            chemin_logo_jpg = os.path.join(tmpdir, "entite_logo.jpg")
            with open(chemin_logo_jpg, "wb") as f:
                f.write(jpeg_min)

            img_jpg = charger_image(chemin_logo_jpg)
            self.assertIsNotNone(img_jpg)
            self.assertEqual(img_jpg["format"], "jpeg")
            self.assertEqual((img_jpg["width"], img_jpg["height"]), (40, 20))

            # 2. Enregistrement des noms d'entité, dirigeant, directeur financier et logo entité
            cfg = charger_parametres_locaux()
            cfg["liasse_entite"] = "Holding Familiale Dupont"
            cfg["liasse_dirigeant"] = "Jean Dupont"
            cfg["liasse_directeur_financier"] = "Marie Martin"
            cfg["liasse_logo_entite"] = chemin_logo_jpg
            ok_save, msg_save = enregistrer_parametres_locaux(cfg, tracer_audit=False)
            self.assertTrue(ok_save, msg_save)

            cfg_relue = charger_parametres_locaux()
            self.assertEqual(cfg_relue["liasse_entite"], "Holding Familiale Dupont")
            self.assertEqual(cfg_relue["liasse_dirigeant"], "Jean Dupont")
            self.assertEqual(cfg_relue["liasse_directeur_financier"], "Marie Martin")
            self.assertEqual(cfg_relue["liasse_logo_entite"], chemin_logo_jpg)

            # 3. Génération d'une liasse -> page de garde avec les 2 logos (/Im1 PNG + /Im2 JPEG)
            chemin_pdf = os.path.join(tmpdir, "liasse_garde.pdf")
            ok, msg, meta = generer_liasse_pdf(
                annee=annee,
                mois=6,
                est_cloture=False,
                sections=["synthese"],
                chemin_sortie=chemin_pdf,
            )
            self.assertTrue(ok, msg)
            self.assertGreaterEqual(meta["nb_pages"], 2)  # Page de garde + Synthèse
            with open(chemin_pdf, "rb") as f:
                raw = f.read()
            self.assertIn(b"/Subtype /Image", raw)
            self.assertIn(b"/SMask", raw)
            self.assertIn(b"/DCTDecode", raw)
            flux = _decompresser_flux_pdf(raw)
            self.assertIn(b"/Im1 Do", flux)
            self.assertIn(b"/Im2 Do", flux)
            self.assertIn(b"HOLDING FAMILIALE DUPONT", flux)
            self.assertIn(b"Jean Dupont", flux)
            self.assertIn(b"Marie Martin", flux)
            self.assertIn(b"GOUVERNANCE & VISAS DE VALIDATION", flux)

    def test_rotation_intermediaires_et_sanctuarisation_cloture(self):
        """Vérifie la purge limitée des intermédiaires et la sanctuarisation (0444 + SHA-256 + réédition) des clôtures."""
        import stat
        from core.parametres import (
            charger_parametres_locaux,
            enregistrer_parametres_locaux,
            obtenir_dossier_exports_analyse,
            obtenir_dossier_sav_cloture,
        )

        # 1. Rotation des liasses intermédiaires : ne touche qu'aux Liasse_Intermediaire_*.pdf
        with tempfile.TemporaryDirectory() as tmpdir:
            fichiers_inter = [
                f"Liasse_Intermediaire_2026_0{i}_2026010{i}_100000.pdf" for i in range(1, 5)
            ]
            for idx, nom in enumerate(fichiers_inter):
                p = os.path.join(tmpdir, nom)
                with open(p, "wb") as f:
                    f.write(b"%PDF-1.4\n")
                os.utime(p, (1000 + idx * 10, 1000 + idx * 10))
            # Fichiers voisins protégés (CSV et clôture)
            csv_protect = os.path.join(tmpdir, "Bilan_2026.csv")
            with open(csv_protect, "w", encoding="utf-8") as f:
                f.write("test\n")

            nb_sup = _purger_liasses_intermediaires(tmpdir, max_conserves=2)
            self.assertEqual(nb_sup, 2)
            restants = sorted(os.listdir(tmpdir))
            self.assertIn("Bilan_2026.csv", restants)
            restants_pdf = [r for r in restants if r.startswith("Liasse_Intermediaire_")]
            self.assertEqual(len(restants_pdf), 2)
            self.assertEqual(restants_pdf, fichiers_inter[2:])

        # 2. Persistance du paramètre retention_liasses_intermediaires
        cfg = charger_parametres_locaux()
        cfg["retention_liasses_intermediaires"] = 3
        ok_s, msg_s = enregistrer_parametres_locaux(cfg, tracer_audit=False)
        self.assertTrue(ok_s, msg_s)
        self.assertEqual(charger_parametres_locaux()["retention_liasses_intermediaires"], 3)

        # 3. Clôture -> PDF sanctuarisé (0444 + .sha256) et réédition sans écraser l'original
        annee = session.obtenir_exercice_actif()
        self._creer_plan_minimal(annee)
        ok_init, msg_init = initialiser_nouvel_exercice_contexte(annee + 1, annee)
        self.assertTrue(ok_init, msg_init)
        _ajouter_op(
            f"10/06/{annee}",
            "Recette clôture",
            [("51210", 500.0, 0.0), ("70100", 0.0, 500.0)],
        )
        ok_clo, msg_clo = executer_cloture_definitive(annee)
        self.assertTrue(ok_clo, msg_clo)

        chemin_officiel = os.path.join(
            obtenir_dossier_sav_cloture(), f"Liasse_Cloture_{annee}.pdf"
        )
        self.assertTrue(os.path.isfile(chemin_officiel))
        self.assertTrue(os.path.isfile(f"{chemin_officiel}.sha256"))

        # Vérification lecture seule (aucun bit d'écriture) et intégrité SHA-256
        mode = stat.S_IMODE(os.stat(chemin_officiel).st_mode)
        self.assertEqual(mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH), 0)
        ok_int, msg_int = verifier_integrite_liasse_cloture(chemin_officiel)
        self.assertTrue(ok_int, msg_int)

        # Réédition depuis Menu 3.6 -> écrite dans Exports_Analyse sans écraser l'original
        ok_re, msg_re, meta_re = generer_liasse_pdf(annee=annee, mois=12, est_cloture=True)
        self.assertTrue(ok_re, msg_re)
        self.assertTrue(meta_re["est_reedition"])
        self.assertNotEqual(meta_re["chemin"], chemin_officiel)
        self.assertEqual(
            os.path.dirname(meta_re["chemin"]), obtenir_dossier_exports_analyse()
        )
        self.assertIn("_reedition_", os.path.basename(meta_re["chemin"]))
        # L'original reste intègre
        ok_int2, _ = verifier_integrite_liasse_cloture(chemin_officiel)
        self.assertTrue(ok_int2)


if __name__ == "__main__":
    unittest.main()
