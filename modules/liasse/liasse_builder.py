# ==============================================================================
# FICHIER : modules/liasse/liasse_builder.py
# RÔLE    : Orchestrateur métier de génération PDF de la Liasse Comptable &
#           Patrimoniale (modes Intermédiaire mensuel et Clôture définitive).
#           Réutilise intégralement les modules de calcul et XML existants.
# ==============================================================================
from __future__ import annotations

import calendar
from datetime import date, datetime
from decimal import Decimal
import hashlib
import os
import stat
from typing import Any

import core.bdd as bdd
from core.parametres import (
    RETENTION_LIASSES_DEFAUT,
    charger_parametres_locaux,
    obtenir_dossier_exports_analyse,
    obtenir_dossier_sav_cloture,
)
from core.version import (
    NOM_LOGICIEL,
    SOUS_TITRE_LOGICIEL,
    obtenir_infos_version,
)
from modules.analyse.bilan_data import calculer_bilan
from modules.analyse.budget_data import calculer_suivi_budget
from modules.analyse.compte_resultat_data import calculer_compte_resultat
from modules.analyse.controles_compta_data import (
    executer_controles_comptables,
    lister_controles_disponibles,
)
from modules.analyse.financement_data import calculer_tableau_financement
from modules.analyse.moteur_etats import charger_mouvements_exercice
from modules.analyse.tableau_bord_data import charger_config_tableau_bord_xml
from modules.banque.banques_data import lister_comptes_bancaires
from modules.comptabilite.balance_data import obtenir_donnees_balance
from modules.comptabilite.immobilisations_data import (
    controler_concordance_actif,
    lister_immobilisations,
    lister_plan_amortissement,
)
from modules.liasse.pdf_layout import (
    COULEUR_BLANC,
    COULEUR_BORDURE,
    COULEUR_FOND_SECTION,
    COULEUR_FOND_ZEBRA,
    COULEUR_ORANGE,
    COULEUR_PRIMAIRE,
    COULEUR_ROUGE,
    COULEUR_SECONDAIRE,
    COULEUR_TEXTE,
    COULEUR_TEXTE_DISCRET,
    COULEUR_VERT,
    COULEUR_VERT_FOND,
    LiasseLayout,
    formater_euros,
    formater_pct,
)
from modules.liasse.ratios_data import calculer_ratios_financiers
from modules.tiers.tiers_data import (
    lister_echeancier_global,
    lister_tiers_avec_soldes,
)
from modules.tiers.tiers_suivi_data import lister_synthese_partenaires
from utils.montants import ZERO_DECIMAL, arrondir_decimal

NOMS_MOIS_FR = {
    1: "Janvier",
    2: "Février",
    3: "Mars",
    4: "Avril",
    5: "Mai",
    6: "Juin",
    7: "Juillet",
    8: "Août",
    9: "Septembre",
    10: "Octobre",
    11: "Novembre",
    12: "Décembre",
}

SECTIONS_LIASSE: list[tuple[str, str]] = [
    ("synthese", "1. Page de Synthèse (Tableau de Bord)"),
    ("banque", "2. État des Soldes Bancaires et de Trésorerie"),
    ("bilan", "3. Bilan Comptable (Actif / Passif)"),
    ("compte_resultat", "4. Compte de Résultat & SIG"),
    ("budget", "5. Exécution du Budget Prévisionnel"),
    ("ratios", "6. Tableau d'Analyse Financière & Ratios"),
    ("annexes", "7. Annexes Comptables (Immos, Échéances, Tiers, Flux)"),
    ("balances", "8. Balances Comptables (Avant & Après Résultat)"),
    ("controles", "9. Rapport des Contrôles Comptables"),
]

PROFILS_LIASSE: dict[str, list[str]] = {
    "complet": [code for code, _ in SECTIONS_LIASSE],
    "mensuel": ["synthese", "banque", "compte_resultat", "budget", "controles"],
}

FILIGRANE_INTERMEDIAIRE = "SITUATION INTERMEDIAIRE - DOCUMENT NON DEFINITIF"


def calculer_bornes_fin_de_mois(annee: int, mois: int) -> tuple[str, str, date]:
    """Retourne ('01/01/AAAA', 'JJ/MM/AAAA', date_fin) au dernier jour exact du mois."""
    if not (1 <= int(mois) <= 12):
        raise ValueError(f"Mois invalide : {mois} (attendu 1..12).")
    an = int(annee)
    m = int(mois)
    dernier_jour = calendar.monthrange(an, m)[1]
    dt_fin = date(an, m, dernier_jour)
    return f"01/01/{an}", dt_fin.strftime("%d/%m/%Y"), dt_fin


def _date_fr_vers_date(date_str: str | None) -> date | None:
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def _date_fr_vers_iso(date_str: str) -> str:
    return datetime.strptime(date_str.strip(), "%d/%m/%Y").strftime("%Y-%m-%d")


def _exercice_existe_et_etat(annee: int) -> tuple[bool, bool]:
    """Retourne (existe, est_cloture) pour un exercice."""
    conn = bdd.get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT est_cloture FROM exercices WHERE annee = ?;", (annee,))
        row = cur.fetchone()
        if not row:
            return False, False
        return True, bool(row["est_cloture"] == 1)
    finally:
        conn.close()


def _extraire_soldes_bancaires_a_date(annee: int, date_fin: str) -> list[dict]:
    """Calcule la situation bancaire par compte configuré arrêtée à date_fin."""
    comptes_bnq = lister_comptes_bancaires(uniquement_actifs=True)
    date_fin_iso = _date_fr_vers_iso(date_fin)
    resultats: list[dict] = []

    conn = bdd.get_connection()
    try:
        cur = conn.cursor()
        for cb in comptes_bnq:
            id_cb = cb["id_compte_banque"]
            cpts_lies = cb.get("comptes_lies") or []
            if cpts_lies:
                placeholders = ",".join("?" for _ in cpts_lies)
                cur.execute(
                    f"""
                    SELECT
                        COALESCE(SUM(m.debit - m.credit), 0.0) AS solde_compta,
                        COALESCE(SUM(CASE WHEN COALESCE(m.est_rapproche, 0) = 0
                                          THEN (m.debit - m.credit) ELSE 0.0 END), 0.0) AS en_rappro,
                        SUM(CASE WHEN COALESCE(m.est_rapproche, 0) = 0 THEN 1 ELSE 0 END) AS nb_non_rappro
                    FROM mouvements m
                    INNER JOIN operations o ON m.id_op = o.id_op
                    WHERE o.annee = ?
                      AND COALESCE(o.type_op, 'COURANTE') != 'CLOTURE'
                      AND (substr(o.date_op, 7, 4) || '-' || substr(o.date_op, 4, 2) || '-' || substr(o.date_op, 1, 2)) <= ?
                      AND TRIM(m.id_compte) IN ({placeholders});
                    """,
                    (annee, date_fin_iso, *cpts_lies),
                )
                row = cur.fetchone()
                solde_compta = arrondir_decimal(row["solde_compta"])
                en_rappro = arrondir_decimal(row["en_rappro"])
                nb_non_rappro = int(row["nb_non_rappro"] or 0)
            else:
                solde_compta = ZERO_DECIMAL
                en_rappro = ZERO_DECIMAL
                nb_non_rappro = 0

            solde_pointe = arrondir_decimal(solde_compta - en_rappro)

            # Date du dernier pointage / contrôle bancaire sur l'exercice
            cur.execute(
                """
                SELECT MAX(date_rapprochement) AS d_rap
                FROM rapprochements_banque rb
                INNER JOIN releves_lignes rl ON rl.id_releve_ligne = rb.id_releve_ligne
                WHERE rl.id_compte_banque = ? AND rl.annee = ?;
                """,
                (id_cb, annee),
            )
            r_rap = cur.fetchone()
            date_pointage = r_rap["d_rap"] if (r_rap and r_rap["d_rap"]) else ""
            if not date_pointage:
                cur.execute(
                    """
                    SELECT date_controle, est_conforme
                    FROM controles_bancaires
                    WHERE id_compte_banque = ? AND annee = ?
                    ORDER BY id_controle DESC LIMIT 1;
                    """,
                    (id_cb, annee),
                )
                r_ctrl = cur.fetchone()
                if r_ctrl and r_ctrl["date_controle"]:
                    date_pointage = str(r_ctrl["date_controle"])[:10]

            resultats.append(
                {
                    "nom": f"{cb['nom_banque']} - {cb['libelle']}",
                    "comptes": ", ".join(cpts_lies) if cpts_lies else "-",
                    "type_compte": cb.get("type_compte", "BANQUE"),
                    "solde_comptable": solde_compta,
                    "en_rapprochement": en_rappro,
                    "nb_non_rappro": nb_non_rappro,
                    "solde_pointe": solde_pointe,
                    "date_pointage": date_pointage or "Aucun",
                }
            )
    finally:
        conn.close()
    return resultats


def _extraire_echeances_emprunts_16(annee: int, date_fin_dt: date) -> list[dict]:
    """Calcule le capital restant dû et la ventilation <= 1 an / > 1 an des emprunts (16*).

    S'appuie sur les soldes comptables 16* à date_fin et sur les échéanciers
    d'abonnements multi-lignes (abonnements_echeances_lignes / abonnements_lignes).
    """
    date_fin_iso = date_fin_dt.strftime("%Y-%m-%d")
    try:
        date_plus_1an = date(date_fin_dt.year + 1, date_fin_dt.month, date_fin_dt.day)
    except ValueError:
        # Cas 29 février -> 28 février N+1
        date_plus_1an = date(date_fin_dt.year + 1, date_fin_dt.month, 28)

    conn = bdd.get_connection()
    try:
        cur = conn.cursor()
        # 1. Comptes 16* à solde créditeur non nul à date_fin
        cur.execute(
            """
            SELECT
                TRIM(m.id_compte) AS id_compte,
                COALESCE(p.libelle, TRIM(m.id_compte)) AS libelle,
                ROUND(COALESCE(SUM(m.credit - m.debit), 0.0), 2) AS crd
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN plan_de_comptes p ON p.id_compte = TRIM(m.id_compte) AND p.annee = o.annee
            WHERE o.annee = ?
              AND COALESCE(o.type_op, 'COURANTE') != 'CLOTURE'
              AND (substr(o.date_op, 7, 4) || '-' || substr(o.date_op, 4, 2) || '-' || substr(o.date_op, 1, 2)) <= ?
              AND TRIM(m.id_compte) LIKE '16%'
            GROUP BY TRIM(m.id_compte), p.libelle
            HAVING ABS(ROUND(COALESCE(SUM(m.credit - m.debit), 0.0), 2)) >= 0.01
            ORDER BY TRIM(m.id_compte) ASC;
            """,
            (annee, date_fin_iso),
        )
        emprunts = cur.fetchall()
        if not emprunts:
            return []

        lignes_out: list[dict] = []
        for emp in emprunts:
            cpt = emp["id_compte"]
            crd = arrondir_decimal(emp["crd"])
            if crd <= ZERO_DECIMAL:
                continue

            part_moins_1an = ZERO_DECIMAL
            nb_echeances = 0
            mois_couverts: set[tuple[int, int]] = set()

            # 2a. Échéances déjà générées (multi-lignes) dans (date_fin_dt, date_plus_1an]
            cur.execute(
                """
                SELECT ae.annee, ae.mois, ae.date_echeance, ael.debit
                FROM abonnements_echeances_lignes ael
                INNER JOIN abonnements_echeances ae ON ae.id_echeance = ael.id_echeance
                WHERE TRIM(ael.id_compte) = ?
                  AND ael.debit > 0
                  AND ae.annee IN (?, ?);
                """,
                (cpt, date_fin_dt.year, date_fin_dt.year + 1),
            )
            for row_ech in cur.fetchall():
                dt_ech = _date_fr_vers_date(row_ech["date_echeance"])
                if dt_ech and date_fin_dt < dt_ech <= date_plus_1an:
                    part_moins_1an += arrondir_decimal(row_ech["debit"])
                    nb_echeances += 1
                    mois_couverts.add((int(row_ech["annee"]), int(row_ech["mois"])))

            # 2b. Échéances simples (2 lignes) éventuelles débitant le 16*
            cur.execute(
                """
                SELECT ae.annee, ae.mois, ae.date_echeance, ae.montant
                FROM abonnements_echeances ae
                WHERE TRIM(ae.compte_debit) = ?
                  AND ae.montant > 0
                  AND ae.annee IN (?, ?)
                  AND NOT EXISTS (
                      SELECT 1 FROM abonnements_echeances_lignes ael
                      WHERE ael.id_echeance = ae.id_echeance
                  );
                """,
                (cpt, date_fin_dt.year, date_fin_dt.year + 1),
            )
            for row_ech in cur.fetchall():
                dt_ech = _date_fr_vers_date(row_ech["date_echeance"])
                if dt_ech and date_fin_dt < dt_ech <= date_plus_1an:
                    part_moins_1an += arrondir_decimal(row_ech["montant"])
                    nb_echeances += 1
                    mois_couverts.add((int(row_ech["annee"]), int(row_ech["mois"])))

            # 2c. Plan pluriannuel importé (ex. tableau d'amortissement XML) pour les mois
            #     non encore générés dans abonnements_echeances (exact au centime près)
            cur.execute(
                """
                SELECT app.annee, app.mois, app.date_echeance, app.debit
                FROM abonnements_plan_pluriannuel app
                INNER JOIN abonnements a ON a.id_abonnement = app.id_abonnement
                WHERE a.actif = 1
                  AND TRIM(app.id_compte) = ?
                  AND app.debit > 0
                  AND app.annee IN (?, ?);
                """,
                (cpt, date_fin_dt.year, date_fin_dt.year + 1),
            )
            for row_pl in cur.fetchall():
                cle_ym = (int(row_pl["annee"]), int(row_pl["mois"]))
                if cle_ym in mois_couverts:
                    continue
                dt_ech = _date_fr_vers_date(row_pl["date_echeance"])
                if dt_ech and date_fin_dt < dt_ech <= date_plus_1an:
                    part_moins_1an += arrondir_decimal(row_pl["debit"])
                    nb_echeances += 1
                    mois_couverts.add(cle_ym)

            # 2d. Projection sur les mois de (date_fin_dt, date_plus_1an] non encore générés
            #     à partir des modèles d'abonnements actifs (hors plans pluriannuels déjà traités)
            cur.execute(
                """
                SELECT a.id_abonnement, a.date_debut, a.date_fin, a.jour_prelevement,
                       COALESCE(
                           (SELECT SUM(al.debit) FROM abonnements_lignes al
                            WHERE al.id_abonnement = a.id_abonnement AND TRIM(al.id_compte) = ?),
                           CASE WHEN TRIM(a.compte_debit) = ? THEN a.montant ELSE 0.0 END
                       ) AS capital_mensuel
                FROM abonnements a
                WHERE a.actif = 1
                  AND NOT EXISTS (
                      SELECT 1 FROM abonnements_plan_pluriannuel app
                      WHERE app.id_abonnement = a.id_abonnement
                  );
                """,
                (cpt, cpt),
            )
            for abo in cur.fetchall():
                cap_mensuel = arrondir_decimal(abo["capital_mensuel"])
                if cap_mensuel <= ZERO_DECIMAL:
                    continue
                dt_deb_abo = _date_fr_vers_date(abo["date_debut"]) or date(1900, 1, 1)
                dt_fin_abo = _date_fr_vers_date(abo["date_fin"]) or date(2999, 12, 31)
                jour_p = max(1, min(31, int(abo["jour_prelevement"] or 1)))
                # Parcourt les 12 mois suivant date_fin_dt
                y_cur, m_cur = date_fin_dt.year, date_fin_dt.month
                for _ in range(12):
                    m_cur += 1
                    if m_cur > 12:
                        m_cur = 1
                        y_cur += 1
                    if (y_cur, m_cur) in mois_couverts:
                        continue
                    j_eff = min(jour_p, calendar.monthrange(y_cur, m_cur)[1])
                    dt_proj = date(y_cur, m_cur, j_eff)
                    if dt_deb_abo <= dt_proj <= dt_fin_abo and date_fin_dt < dt_proj <= date_plus_1an:
                        part_moins_1an += cap_mensuel
                        nb_echeances += 1

            a_echeancier = nb_echeances > 0
            if a_echeancier:
                part_moins_1an = min(crd, arrondir_decimal(part_moins_1an))
                part_plus_1an = arrondir_decimal(crd - part_moins_1an)
            else:
                part_moins_1an = ZERO_DECIMAL
                part_plus_1an = crd

            lignes_out.append(
                {
                    "id_compte": cpt,
                    "libelle": emp["libelle"],
                    "crd": crd,
                    "moins_1an": part_moins_1an,
                    "plus_1an": part_plus_1an,
                    "nb_echeances": nb_echeances,
                    "a_echeancier": a_echeancier,
                }
            )
        return lignes_out
    finally:
        conn.close()


def _charger_archive_cloture(annee: int) -> list[dict] | None:
    """Charge la balance avant résultat archivée lors de la clôture si elle existe."""
    conn = bdd.get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id_compte, libelle, total_debit, total_credit, solde_debiteur, solde_crediteur
            FROM archives_cloture
            WHERE annee = ?
            ORDER BY id_compte ASC;
            """,
            (annee,),
        )
        rows = cur.fetchall()
        if not rows:
            return None
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _simuler_balance_apres_resultat(lignes_balance_imputables: list[dict]) -> list[dict]:
    """Produit la balance après affectation théorique (solde des 6/7 viré sur 12000/12900)."""
    sortie: list[dict] = []
    tot_produits = ZERO_DECIMAL
    tot_charges = ZERO_DECIMAL
    for lg in lignes_balance_imputables:
        cpt = str(lg["id_compte"])
        s_deb = arrondir_decimal(lg["solde_debiteur"])
        s_cred = arrondir_decimal(lg["solde_crediteur"])
        if cpt.startswith("7"):
            tot_produits += s_cred - s_deb
            continue
        if cpt.startswith("6"):
            tot_charges += s_deb - s_cred
            continue
        sortie.append(dict(lg))

    resultat = arrondir_decimal(tot_produits - tot_charges)
    if abs(resultat) >= Decimal("0.01"):
        cpt_res = "12000" if resultat >= ZERO_DECIMAL else "12900"
        lib_res = (
            "Résultat de l'exercice (bénéfice)"
            if resultat >= ZERO_DECIMAL
            else "Résultat de l'exercice (perte)"
        )
        sortie.append(
            {
                "id_compte": cpt_res,
                "libelle": lib_res,
                "total_debit": abs(resultat) if resultat < ZERO_DECIMAL else ZERO_DECIMAL,
                "total_credit": resultat if resultat >= ZERO_DECIMAL else ZERO_DECIMAL,
                "solde_debiteur": abs(resultat) if resultat < ZERO_DECIMAL else ZERO_DECIMAL,
                "solde_crediteur": resultat if resultat >= ZERO_DECIMAL else ZERO_DECIMAL,
            }
        )
    sortie.sort(key=lambda x: str(x["id_compte"]))
    return sortie


def _extraire_totaux_budget_charges(budget: dict) -> tuple[Decimal, Decimal]:
    """Retourne (prevu_charges, realise_charges) depuis calculer_suivi_budget()."""
    vp = budget.get("valeurs_prevues") or {}
    vr = budget.get("valeurs_reelles") or {}
    prevu = arrondir_decimal(vp.get("charges_decaissables", ZERO_DECIMAL))
    realise = arrondir_decimal(vr.get("charges_decaissables", ZERO_DECIMAL))
    return prevu, realise


def _construire_contexte_ratios(
    bilan: dict, cr: dict, fin: dict, budget: dict
) -> dict[str, Decimal]:
    """Assemble le dictionnaire de variables Decimal partagé avec analyse_ratios.xml."""
    ctx: dict[str, Decimal] = {}
    for etat in (bilan, cr, fin):
        for lg in etat.get("lignes", []):
            if lg.get("id") and lg.get("type") in ("rubrique", "total"):
                ctx[lg["id"]] = arrondir_decimal(lg.get("montant", ZERO_DECIMAL))
    bud_prevu, bud_realise = _extraire_totaux_budget_charges(budget)
    ctx["budget_prevu"] = bud_prevu
    ctx["budget_realise"] = bud_realise
    return ctx


def _extraire_valeurs_etat(etat: dict | None) -> dict[str, Decimal]:
    if not etat:
        return {}
    return {
        lg["id"]: arrondir_decimal(lg.get("montant", ZERO_DECIMAL))
        for lg in etat.get("lignes", [])
        if lg.get("id") and lg.get("type") in ("rubrique", "total")
    }


def _resoudre_chemin_logo() -> str | None:
    """Retourne le chemin absolu du logo du logiciel s'il existe sur disque."""
    candidats = (
        os.path.join(bdd.BASE_DIR, "Asset", "Image", "Logo.png"),
        os.path.join(bdd.BASE_DIR, "Asset", "Images", "logo.png"),
        os.path.join(bdd.BASE_DIR, "Asset", "Images", "Logo.png"),
    )
    for chemin in candidats:
        if os.path.isfile(chemin):
            return chemin
    return None


def _adapter_dimensions_image(
    w_px: int, h_px: int, max_w_mm: float, max_h_mm: float
) -> tuple[float, float]:
    """Calcule (w_mm, h_mm) en conservant exactement le ratio dans une boîte max."""
    if w_px <= 0 or h_px <= 0:
        return max_w_mm, max_h_mm
    echelle = min(max_w_mm / float(w_px), max_h_mm / float(h_px))
    return float(w_px) * echelle, float(h_px) * echelle


def _rendre_page_de_garde(
    layout: LiasseLayout,
    annee: int,
    mois: int,
    date_debut: str,
    date_fin: str,
    est_cloture: bool,
    horodatage: str,
    nb_anomalies: int,
    nb_controles_total: int,
    cfg_locale: dict,
    infos_version: dict,
) -> None:
    """Page 1 dédiée : page de garde institutionnelle avec logo logiciel, logo entité et signatures."""
    page = layout.nouvelle_page(paysage=False, afficher_entete=False)
    layout.doc.ajouter_signet("Page de garde", 0, y_mm=0.0)

    w_page = page.largeur_mm
    m_g = layout.marge_g
    w_ut = layout.largeur_utile

    # 1. Bandeau supérieur institutionnel avec logo du logiciel en petit
    page.dessiner_rectangle(0.0, 0.0, w_page, 26.0, remplissage=COULEUR_PRIMAIRE)
    page.dessiner_rectangle(0.0, 26.0, w_page, 2.2, remplissage=COULEUR_SECONDAIRE)

    chemin_logo_log = _resoudre_chemin_logo()
    info_logo_log = (
        layout.doc.enregistrer_image(chemin_logo_log) if chemin_logo_log else None
    )
    x_texte_bandeau = m_g
    if info_logo_log is not None:
        nom_im_log, w_px_l, h_px_l = info_logo_log
        # Petit cartouche blanc discret (18x18 mm) pour un contraste net sur le bleu marine
        cadre_mm = 18.0
        y_cadre = 4.0
        page.dessiner_rectangle(
            m_g,
            y_cadre,
            cadre_mm,
            cadre_mm,
            remplissage=COULEUR_BLANC,
            bordure=(0.75, 0.82, 0.92),
            epaisseur_pt=0.4,
        )
        w_l, h_l = _adapter_dimensions_image(w_px_l, h_px_l, 15.0, 15.0)
        page.dessiner_image(
            nom_im_log,
            m_g + (cadre_mm - w_l) / 2.0,
            y_cadre + (cadre_mm - h_l) / 2.0,
            w_l,
            h_l,
        )
        x_texte_bandeau = m_g + cadre_mm + 5.0

    version_txt = infos_version.get("version", "v1.0")
    page.dessiner_texte(
        x_texte_bandeau,
        11.8,
        f"{NOM_LOGICIEL}  -  {SOUS_TITRE_LOGICIEL}",
        police="HB",
        taille_pt=11.0,
        couleur=COULEUR_BLANC,
    )
    page.dessiner_texte(
        x_texte_bandeau,
        18.4,
        f"Logiciel de comptabilité personnelle  |  Version {version_txt}",
        police="H",
        taille_pt=8.5,
        couleur=(0.82, 0.88, 0.96),
    )

    # 2. Logo de l'entité centré (adapté automatiquement dans 70 x 36 mm max)
    y_cur = 38.0
    chemin_logo_ent = str(cfg_locale.get("liasse_logo_entite") or "").strip()
    if chemin_logo_ent:
        chemin_logo_ent = os.path.expanduser(chemin_logo_ent)
        if not os.path.isabs(chemin_logo_ent):
            chemin_logo_ent = os.path.join(bdd.BASE_DIR, chemin_logo_ent)
    info_logo_ent = (
        layout.doc.enregistrer_image(chemin_logo_ent)
        if (chemin_logo_ent and os.path.isfile(chemin_logo_ent))
        else None
    )
    if info_logo_ent is not None:
        nom_im_e, w_px_e, h_px_e = info_logo_ent
        w_e, h_e = _adapter_dimensions_image(w_px_e, h_px_e, 70.0, 36.0)
        x_logo_e = (w_page - w_e) / 2.0
        # Centrage vertical harmonieux dans la zone dédiée (36 mm)
        y_logo_e = y_cur + (36.0 - h_e) / 2.0
        page.dessiner_image(nom_im_e, x_logo_e, y_logo_e, w_e, h_e)
        y_cur += 36.0 + 10.0
    else:
        y_cur += 16.0

    # 3. Nom de l'entité + Titre principal
    nom_entite = (
        str(cfg_locale.get("liasse_entite") or "Comptabilité Personnelle").strip()
        or "Comptabilité Personnelle"
    )
    page.dessiner_texte(
        w_page / 2.0,
        y_cur,
        nom_entite.upper(),
        police="HB",
        taille_pt=18.0,
        couleur=COULEUR_PRIMAIRE,
        align="center",
    )
    y_cur += 10.0

    page.dessiner_ligne(
        m_g + 28.0, y_cur, w_page - m_g - 28.0, y_cur, couleur=COULEUR_SECONDAIRE, epaisseur_pt=1.0
    )
    y_cur += 11.0

    page.dessiner_texte(
        w_page / 2.0,
        y_cur,
        "LIASSE COMPTABLE & PATRIMONIALE",
        police="HB",
        taille_pt=15.0,
        couleur=COULEUR_TEXTE,
        align="center",
    )
    y_cur += 9.0

    # Badge du mode (Clôture officielle vs Intermédiaire)
    if est_cloture:
        badge_txt = f"CLÔTURE OFFICIELLE DE L'EXERCICE {annee}"
        c_fond, c_bord, c_txt = COULEUR_VERT_FOND, COULEUR_VERT, COULEUR_VERT
    else:
        badge_txt = f"SITUATION INTERMÉDIAIRE AU {date_fin} ({NOMS_MOIS_FR[mois].upper()} {annee})"
        c_fond, c_bord, c_txt = COULEUR_FOND_SECTION, COULEUR_SECONDAIRE, COULEUR_PRIMAIRE

    w_badge = min(w_ut - 16.0, 146.0)
    x_badge = (w_page - w_badge) / 2.0
    page.dessiner_rectangle(
        x_badge, y_cur, w_badge, 10.0, remplissage=c_fond, bordure=c_bord, epaisseur_pt=0.8
    )
    page.dessiner_texte(
        w_page / 2.0,
        y_cur + 6.7,
        badge_txt,
        police="HB",
        taille_pt=9.5,
        couleur=c_txt,
        align="center",
    )
    y_cur += 20.0

    # 4. Cartouche d'identification du dossier
    h_cart = 44.0
    page.dessiner_rectangle(
        m_g, y_cur, w_ut, h_cart, remplissage=COULEUR_FOND_ZEBRA, bordure=COULEUR_BORDURE, epaisseur_pt=0.6
    )
    page.dessiner_rectangle(m_g, y_cur, 2.0, h_cart, remplissage=COULEUR_PRIMAIRE)
    page.dessiner_texte(
        m_g + 6.0,
        y_cur + 7.0,
        "IDENTIFICATION DU DOSSIER & TRAÇABILITÉ",
        police="HB",
        taille_pt=9.0,
        couleur=COULEUR_PRIMAIRE,
    )

    statut_ctrl = (
        f"Conforme ({nb_controles_total}/{nb_controles_total} contrôles validés)"
        if nb_anomalies == 0
        else f"{nb_anomalies} anomalie(s) relevée(s) sur {nb_controles_total} contrôles actifs"
    )
    infos_lignes = [
        ("Entité", nom_entite),
        ("Exercice / Période", f"Exercice {annee}  -  Du {date_debut} au {date_fin}"),
        ("Nature du document", "Liasse annuelle définitive (clôture)" if est_cloture else "Arrêté intermédiaire cumulé (non définitif)"),
        ("Logiciel & Version", f"{NOM_LOGICIEL} {version_txt}  |  Extraction SQL du {horodatage}"),
        ("Contrôles comptables", statut_ctrl),
    ]
    y_inf = y_cur + 14.0
    for etiquette, valeur in infos_lignes:
        page.dessiner_texte(
            m_g + 6.0, y_inf, f"{etiquette} :", police="HB", taille_pt=8.5, couleur=COULEUR_TEXTE_DISCRET
        )
        page.dessiner_texte(
            m_g + 50.0, y_inf, valeur, police="H", taille_pt=8.5, couleur=COULEUR_TEXTE
        )
        y_inf += 5.8

    # 5. Bloc Gouvernance & Signatures de validation (bas de page)
    y_sig = 205.0
    page.dessiner_texte(
        m_g,
        y_sig,
        "GOUVERNANCE & VISAS DE VALIDATION",
        police="HB",
        taille_pt=9.5,
        couleur=COULEUR_PRIMAIRE,
    )
    page.dessiner_ligne(
        m_g, y_sig + 2.0, m_g + w_ut, y_sig + 2.0, couleur=COULEUR_PRIMAIRE, epaisseur_pt=0.6
    )

    y_box = y_sig + 5.5
    h_box = 56.0
    ecart = 6.0
    w_box = (w_ut - ecart) / 2.0

    nom_dirigeant = str(cfg_locale.get("liasse_dirigeant") or "").strip() or "(Non renseigné)"
    nom_daf = str(cfg_locale.get("liasse_directeur_financier") or "").strip() or "(Non renseigné)"

    signataires = [
        ("LE DIRIGEANT", nom_dirigeant, "Mention « Lu et approuvé » & signature :"),
        ("LE DIRECTEUR FINANCIER", nom_daf, "Mention « Certifié sincère et véritable » & signature :"),
    ]

    for idx, (fonction, nom_pers, mention) in enumerate(signataires):
        xb = m_g + idx * (w_box + ecart)
        page.dessiner_rectangle(
            xb, y_box, w_box, h_box, remplissage=COULEUR_BLANC, bordure=COULEUR_BORDURE, epaisseur_pt=0.6
        )
        page.dessiner_rectangle(xb, y_box, w_box, 7.0, remplissage=COULEUR_FOND_SECTION)
        page.dessiner_texte(
            xb + 3.5, y_box + 4.8, fonction, police="HB", taille_pt=8.5, couleur=COULEUR_PRIMAIRE
        )
        page.dessiner_texte(
            xb + 3.5, y_box + 13.5, nom_pers, police="HB", taille_pt=10.0, couleur=COULEUR_TEXTE
        )
        page.dessiner_texte(
            xb + 3.5,
            y_box + 20.5,
            "Fait à ________________________, le ____ / ____ / ________",
            police="H",
            taille_pt=7.8,
            couleur=COULEUR_TEXTE_DISCRET,
        )
        page.dessiner_texte(
            xb + 3.5,
            y_box + 27.0,
            mention,
            police="HI",
            taille_pt=7.5,
            couleur=COULEUR_TEXTE_DISCRET,
        )
        # Ligne discrète de signature en bas du cadre
        page.dessiner_ligne(
            xb + 6.0,
            y_box + h_box - 6.0,
            xb + w_box - 6.0,
            y_box + h_box - 6.0,
            couleur=COULEUR_BORDURE,
            epaisseur_pt=0.4,
        )


def _rendre_section_synthese(
    layout: LiasseLayout,
    annee: int,
    mois: int,
    date_debut: str,
    date_fin: str,
    est_cloture: bool,
    horodatage: str,
    bilan: dict,
    cr: dict,
    fin: dict,
    budget: dict,
    nb_anomalies: int,
    nb_controles_total: int,
) -> None:
    """Section 1 : Page de garde / Synthèse KPI."""
    mode_lib = (
        f"CLÔTURE DE L'EXERCICE {annee}"
        if est_cloture
        else f"SITUATION INTERMÉDIAIRE AU {date_fin} ({NOMS_MOIS_FR[mois]} {annee})"
    )
    layout.ajouter_titre_section(
        "1. SYNTHÈSE GÉNÉRALE & INDICATEURS CLÉS",
        sous_titre=f"{mode_lib}  |  Période : du {date_debut} au {date_fin}",
        nouvelle_page=True,
    )

    val_cr = _extraire_valeurs_etat(cr)
    val_fin = _extraire_valeurs_etat(fin)
    val_bil = _extraire_valeurs_etat(bilan)

    res_net = val_cr.get("resultat_net", ZERO_DECIMAL)
    treso_nette = val_fin.get("treso_nette", ZERO_DECIMAL)
    caf_brute = val_fin.get("caf_brute", ZERO_DECIMAL)
    bud_prevu, bud_real = _extraire_totaux_budget_charges(budget)
    taux_bud = (
        float((bud_real / bud_prevu) * Decimal("100"))
        if bud_prevu > ZERO_DECIMAL
        else None
    )

    cartes = [
        {
            "titre": "RÉSULTAT NET",
            "valeur": formater_euros(res_net, signe=True),
            "detail": "Excédent" if res_net >= ZERO_DECIMAL else "Déficit",
            "couleur": COULEUR_VERT if res_net >= ZERO_DECIMAL else COULEUR_ROUGE,
        },
        {
            "titre": "TRÉSORERIE NETTE",
            "valeur": formater_euros(treso_nette),
            "detail": "Banques + Livrets + Caisse",
            "couleur": COULEUR_PRIMAIRE if treso_nette >= ZERO_DECIMAL else COULEUR_ROUGE,
        },
        {
            "titre": "CAF BRUTE (ÉPARGNE)",
            "valeur": formater_euros(caf_brute, signe=True),
            "detail": f"CAF nette : {formater_euros(val_fin.get('caf_nette', ZERO_DECIMAL), signe=True)}",
            "couleur": COULEUR_SECONDAIRE if caf_brute >= ZERO_DECIMAL else COULEUR_ROUGE,
        },
        {
            "titre": "BUDGET CHARGES",
            "valeur": formater_pct(taux_bud) if taux_bud is not None else "N/A",
            "detail": f"{formater_euros(bud_real)} / {formater_euros(bud_prevu)}",
            "couleur": (
                COULEUR_ROUGE
                if (taux_bud is not None and taux_bud > 100.0)
                else COULEUR_VERT
            ),
        },
    ]
    layout.dessiner_grille_kpi(cartes, par_ligne=4)

    # Encadré d'identification et de statut documentaire
    statut_ctrl = (
        f"Tous les contrôles sont conformes ({nb_controles_total}/{nb_controles_total})"
        if nb_anomalies == 0
        else f"{nb_anomalies} anomalie(s) détectée(s) sur {nb_controles_total} contrôles actifs"
    )
    layout.dessiner_encadre_info(
        "CARACTÉRISTIQUES DU DOCUMENT",
        [
            f"Type d'édition : {'Liasse officielle de clôture définitive' if est_cloture else 'Situation intermédiaire cumulée (document non définitif)'}",
            f"Exercice comptable : {annee}   |   Période couverte : du {date_debut} au {date_fin}",
            f"Extraction SQL réalisée le : {horodatage}",
            f"Synthèse des contrôles comptables : {statut_ctrl}",
        ],
        couleur_accent=COULEUR_VERT if (est_cloture and nb_anomalies == 0) else COULEUR_SECONDAIRE,
    )

    # Tableau synthétique des masses patrimoniales et de gestion
    layout.ajouter_sous_titre("Grandes masses financières de la période")
    lignes_syn = [
        {"valeurs": ["Total Actif (Patrimoine brut net d'amort.)", formater_euros(val_bil.get("total_actif", ZERO_DECIMAL))], "style": "normal"},
        {"valeurs": ["Total Capitaux Propres (dont Résultat)", formater_euros(val_bil.get("total_capitaux_propres", ZERO_DECIMAL))], "style": "normal"},
        {"valeurs": ["Total Dettes (Emprunts & Tiers)", formater_euros(val_bil.get("total_dettes", ZERO_DECIMAL))], "style": "normal"},
        {"valeurs": ["Total Produits de la période", formater_euros(val_cr.get("total_produits", ZERO_DECIMAL))], "style": "normal"},
        {"valeurs": ["Total Charges de la période", formater_euros(val_cr.get("total_charges", ZERO_DECIMAL))], "style": "normal"},
        {"valeurs": ["Résultat Net de la période", formater_euros(res_net, signe=True)], "style": "total"},
    ]
    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Agrégat", "largeur": 130.0, "align": "left"},
            {"titre": "Montant arrêté", "largeur": 54.0, "align": "right"},
        ],
        lignes=lignes_syn,
    )


def _rendre_section_banque(
    layout: LiasseLayout,
    annee: int,
    date_fin: str,
    est_cloture: bool,
) -> None:
    """Section 2 : État des soldes bancaires et de trésorerie."""
    layout.ajouter_titre_section(
        "2. ÉTAT DES SOLDES BANCAIRES ET DE TRÉSORERIE",
        sous_titre=f"Situation des comptes bancaires recensés arrêtée au {date_fin}",
        nouvelle_page=False,
    )
    comptes = _extraire_soldes_bancaires_a_date(annee, date_fin)
    lignes = []
    tot_compta = ZERO_DECIMAL
    tot_rappro = ZERO_DECIMAL
    tot_pointe = ZERO_DECIMAL
    for c in comptes:
        tot_compta += c["solde_comptable"]
        tot_rappro += c["en_rapprochement"]
        tot_pointe += c["solde_pointe"]
        couleurs = {}
        if c["nb_non_rappro"] > 0:
            couleurs[2] = COULEUR_ORANGE if not est_cloture else COULEUR_ROUGE
        lignes.append(
            {
                "valeurs": [
                    f"{c['nom']} ({c['comptes']})",
                    formater_euros(c["solde_comptable"]),
                    f"{formater_euros(c['en_rapprochement'], signe=True)} ({c['nb_non_rappro']})",
                    formater_euros(c["solde_pointe"]),
                    c["date_pointage"],
                ],
                "style": "normal",
                "couleurs_texte": couleurs,
            }
        )
    if comptes:
        lignes.append(
            {
                "valeurs": [
                    "TOTAL COMPTES BANCAIRES RECENSÉS",
                    formater_euros(tot_compta),
                    formater_euros(tot_rappro, signe=True),
                    formater_euros(tot_pointe),
                    "-",
                ],
                "style": "total",
            }
        )

    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Compte / Établissement", "largeur": 68.0, "align": "left"},
            {"titre": "Solde Comptable", "largeur": 30.0, "align": "right"},
            {"titre": "En rapprochement", "largeur": 32.0, "align": "right"},
            {"titre": "Solde Pointé", "largeur": 30.0, "align": "right"},
            {"titre": "Dernier pointage", "largeur": 24.0, "align": "center"},
        ],
        lignes=lignes,
        message_vide="Aucun compte bancaire actif configuré dans le module Banque.",
    )


def _rendre_section_bilan(
    layout: LiasseLayout,
    annee: int,
    date_fin: str,
    bilan: dict,
    bilan_n1: dict | None,
) -> None:
    """Section 3 : Bilan Actif (3 colonnes Brut / Amort. / Net + N-1) & Passif."""
    layout.ajouter_titre_section(
        "3. BILAN COMPTABLE (ACTIF / PASSIF)",
        sous_titre=f"Situation patrimoniale cumulée au {date_fin} (incluant [AN] et résultat à date)",
        nouvelle_page=True,
    )

    val_n = _extraire_valeurs_etat(bilan)
    val_n1 = _extraire_valeurs_etat(bilan_n1)
    avec_n1 = bool(bilan_n1)

    # --- ACTIF en 3 colonnes : Brut | Amort./Dépréc. | Net N (+ Net N-1) ---
    layout.ajouter_sous_titre("ACTIF")
    postes_actif = [
        ("section", "1. ACTIF IMMOBILISÉ", None, None, None),
        ("rub", "Immobilisations incorporelles et corporelles", "immo_corp_brut", "amort_immo", "immo_corp_net"),
        ("rub", "Immobilisations financières (Épargne durable)", "immo_fin", None, "immo_fin"),
        ("sous_total", "TOTAL ACTIF IMMOBILISÉ", None, None, "total_actif_immo"),
        ("section", "2. ACTIF CIRCULANT & TRÉSORERIE", None, None, None),
        ("rub", "Créances (Tiers, Sécurité Sociale, État)", "creances_tiers", None, "creances_tiers"),
        ("rub", "Charges constatées d'avance", "cca_charges", None, "cca_charges"),
        ("rub", "Valeurs Mobilières de Placement (VMP)", "vmp", "deprec_fin", None),
        ("rub", "Banques (Comptes courants)", "banques", None, "banques"),
        ("rub", "Épargne pour charges futures (Livrets)", "epargne_charges_futures", None, "epargne_charges_futures"),
        ("rub", "Caisse & Wallets", "caisse_wallets", None, "caisse_wallets"),
        ("sous_total", "TOTAL ACTIF CIRCULANT & TRÉSORERIE", None, None, "total_actif_circulant"),
        ("total", "TOTAL GÉNÉRAL ACTIF", None, None, "total_actif"),
    ]

    # Calcul des totaux Brut / Amort. pour cohérence des sous-totaux
    brut_immo = val_n.get("immo_corp_brut", ZERO_DECIMAL) + val_n.get("immo_fin", ZERO_DECIMAL)
    amort_immo = val_n.get("amort_immo", ZERO_DECIMAL)
    brut_circ = (
        val_n.get("creances_tiers", ZERO_DECIMAL)
        + val_n.get("cca_charges", ZERO_DECIMAL)
        + val_n.get("vmp", ZERO_DECIMAL)
        + val_n.get("banques", ZERO_DECIMAL)
        + val_n.get("epargne_charges_futures", ZERO_DECIMAL)
        + val_n.get("caisse_wallets", ZERO_DECIMAL)
    )
    deprec_circ = val_n.get("deprec_fin", ZERO_DECIMAL)

    lignes_actif: list[dict] = []
    for kind, lib, id_brut, id_amort, id_net in postes_actif:
        if kind == "section":
            lignes_actif.append({"valeurs": [lib], "style": "section"})
            continue

        if kind == "rub":
            v_brut = val_n.get(id_brut, ZERO_DECIMAL) if id_brut else ZERO_DECIMAL
            v_amort = val_n.get(id_amort, ZERO_DECIMAL) if id_amort else ZERO_DECIMAL
            v_net = val_n.get(id_net, arrondir_decimal(v_brut - v_amort)) if id_net else arrondir_decimal(v_brut - v_amort)
            if avec_n1:
                v_n1_b = val_n1.get(id_brut, ZERO_DECIMAL) if id_brut else ZERO_DECIMAL
                v_n1_a = val_n1.get(id_amort, ZERO_DECIMAL) if id_amort else ZERO_DECIMAL
                v_n1 = val_n1.get(id_net, arrondir_decimal(v_n1_b - v_n1_a)) if id_net else arrondir_decimal(v_n1_b - v_n1_a)
            else:
                v_n1 = None
            row_vals = [
                lib,
                formater_euros(v_brut),
                formater_euros(v_amort) if v_amort != ZERO_DECIMAL else "-",
                formater_euros(v_net),
            ]
        else:
            if id_net == "total_actif_immo":
                tb, ta = brut_immo, amort_immo
            elif id_net == "total_actif_circulant":
                tb, ta = brut_circ, deprec_circ
            else:
                tb, ta = brut_immo + brut_circ, amort_immo + deprec_circ
            v_net = val_n.get(id_net, ZERO_DECIMAL)
            v_n1 = val_n1.get(id_net, ZERO_DECIMAL) if avec_n1 else None
            row_vals = [lib, formater_euros(tb), formater_euros(ta), formater_euros(v_net)]

        if avec_n1:
            row_vals.append(formater_euros(v_n1))
        lignes_actif.append(
            {"valeurs": row_vals, "style": "normal" if kind == "rub" else kind}
        )

    cols_actif = [
        {"titre": "Poste d'Actif", "largeur": 74.0 if avec_n1 else 96.0, "align": "left"},
        {"titre": "Brut", "largeur": 27.0, "align": "right"},
        {"titre": "Amort./Dépréc.", "largeur": 27.0, "align": "right"},
        {"titre": f"Net {annee}", "largeur": 28.0, "align": "right"},
    ]
    if avec_n1:
        cols_actif.append({"titre": f"Net {annee - 1}", "largeur": 28.0, "align": "right"})
    layout.dessiner_tableau(colonnes=cols_actif, lignes=lignes_actif, taille_pt=7.8)

    # --- PASSIF ---
    layout.ajouter_sous_titre("PASSIF")
    lignes_passif: list[dict] = []
    dans_passif = False
    for lg in bilan.get("lignes", []):
        if lg["type"] == "section":
            if "PASSIF" in lg["libelle"].upper():
                dans_passif = True
            if dans_passif:
                lignes_passif.append({"valeurs": [lg["libelle"]], "style": "section"})
            continue
        if not dans_passif:
            continue
        style = (
            "total"
            if lg.get("niveau") == "final"
            else ("sous_total" if lg["type"] == "total" else "normal")
        )
        vals = [lg["libelle"], formater_euros(lg["montant"])]
        if avec_n1:
            vals.append(formater_euros(val_n1.get(lg["id"], ZERO_DECIMAL)))
        lignes_passif.append({"valeurs": vals, "style": style})

    cols_passif = [
        {"titre": "Poste de Passif", "largeur": 124.0 if avec_n1 else 150.0, "align": "left"},
        {"titre": f"Exercice {annee}", "largeur": 30.0, "align": "right"},
    ]
    if avec_n1:
        cols_passif.append({"titre": f"Exercice {annee - 1}", "largeur": 30.0, "align": "right"})
    layout.dessiner_tableau(colonnes=cols_passif, lignes=lignes_passif, taille_pt=7.8)

    # Contrôle d'équilibre Actif == Passif
    ctrl = bilan.get("controle")
    if ctrl:
        ecart = arrondir_decimal(ctrl.get("ecart", ZERO_DECIMAL))
        est_ok = bool(ctrl.get("est_boucle"))
        layout.dessiner_encadre_info(
            "CONTRÔLE D'ÉQUILIBRE DU BILAN",
            [
                f"Total Actif : {formater_euros(ctrl.get('montant_cible', ZERO_DECIMAL))}  |  "
                f"Total Passif : {formater_euros(ctrl.get('montant_reference', ZERO_DECIMAL))}  |  "
                f"Écart : {formater_euros(ecart, signe=True)} -> {'[BOUCLÉ]' if est_ok else '[ANOMALIE D ÉQUILIBRE]'}"
            ],
            couleur_accent=COULEUR_VERT if est_ok else COULEUR_ROUGE,
        )


def _rendre_section_compte_resultat(
    layout: LiasseLayout,
    annee: int,
    date_debut: str,
    date_fin: str,
    cr: dict,
    cr_n1: dict | None,
) -> None:
    """Section 4 : Compte de Résultat & Soldes Intermédiaires de Gestion."""
    layout.ajouter_titre_section(
        "4. COMPTE DE RÉSULTAT & SOLDES INTERMÉDIAIRES",
        sous_titre=f"Produits et charges du {date_debut} au {date_fin} (hors [AN] et [CL])",
        nouvelle_page=True,
    )
    val_n1 = _extraire_valeurs_etat(cr_n1)
    avec_n1 = bool(cr_n1)

    lignes = []
    for lg in cr.get("lignes", []):
        if lg["type"] == "section":
            lignes.append({"valeurs": [lg["libelle"]], "style": "section"})
            continue
        style = (
            "total"
            if lg.get("niveau") == "final"
            else ("sous_total" if lg["type"] == "total" else "normal")
        )
        m_n = arrondir_decimal(lg["montant"])
        vals = [lg["libelle"], formater_euros(m_n)]
        couleurs = {}
        if avec_n1:
            m_n1 = val_n1.get(lg["id"], ZERO_DECIMAL)
            var = arrondir_decimal(m_n - m_n1)
            vals.extend([formater_euros(m_n1), formater_euros(var, signe=True)])
        lignes.append({"valeurs": vals, "style": style, "couleurs_texte": couleurs})

    cols = [
        {"titre": "Rubrique", "largeur": 102.0 if avec_n1 else 150.0, "align": "left"},
        {"titre": f"Période {annee}", "largeur": 28.0, "align": "right"},
    ]
    if avec_n1:
        cols.extend(
            [
                {"titre": f"Période {annee - 1}", "largeur": 28.0, "align": "right"},
                {"titre": "Variation", "largeur": 26.0, "align": "right"},
            ]
        )
    layout.dessiner_tableau(colonnes=cols, lignes=lignes, taille_pt=7.8)

    ctrl = cr.get("controle")
    if ctrl:
        est_ok = bool(ctrl.get("est_boucle"))
        layout.dessiner_encadre_info(
            "CONTRÔLE DE COMPLÉTUDE (CLASSE 7 - CLASSE 6)",
            [
                f"Résultat calculé : {formater_euros(ctrl.get('montant_cible', ZERO_DECIMAL), signe=True)}  |  "
                f"Solde brut (7 - 6) : {formater_euros(ctrl.get('montant_reference', ZERO_DECIMAL), signe=True)}  |  "
                f"Écart : {formater_euros(ctrl.get('ecart', ZERO_DECIMAL), signe=True)} -> {'[BOUCLÉ]' if est_ok else '[COMPTE OUBLIÉ DANS XML]'}"
            ],
            couleur_accent=COULEUR_VERT if est_ok else COULEUR_ROUGE,
        )


def _rendre_section_budget(
    layout: LiasseLayout,
    annee: int,
    date_debut: str,
    date_fin: str,
    budget: dict,
) -> None:
    """Section 5 : Exécution du budget prévisionnel avec barres vectorielles."""
    layout.ajouter_titre_section(
        "5. EXÉCUTION DU BUDGET PRÉVISIONNEL",
        sous_titre=f"Comparatif Prévu vs Réalisé cumulé du {date_debut} au {date_fin}",
        nouvelle_page=True,
    )

    lignes_tbl: list[dict] = []
    for lg in budget.get("lignes", []):
        prevu = arrondir_decimal(lg.get("prevu", ZERO_DECIMAL))
        realise = arrondir_decimal(lg.get("realise", ZERO_DECIMAL))
        ecart = arrondir_decimal(lg.get("ecart", ZERO_DECIMAL))
        if prevu == ZERO_DECIMAL and realise == ZERO_DECIMAL and lg.get("type") == "rubrique":
            continue

        pct = float((realise / prevu) * Decimal("100")) if prevu > ZERO_DECIMAL else None
        style = (
            "total"
            if lg.get("niveau") == "final"
            else ("sous_total" if lg.get("type") == "total" else "normal")
        )
        couleurs = {}
        est_favorable = lg.get("est_favorable")
        if est_favorable is True:
            couleurs[3] = COULEUR_VERT
        elif est_favorable is False:
            couleurs[3] = COULEUR_ROUGE

        row: dict[str, Any] = {
            "valeurs": [
                lg.get("libelle", ""),
                formater_euros(prevu),
                formater_euros(realise),
                formater_euros(ecart, signe=True),
                formater_pct(pct) if pct is not None else "N/A",
            ],
            "style": style,
            "couleurs_texte": couleurs,
        }
        if pct is not None and style == "normal":
            row["barre_col"] = 4
            row["barre_pct"] = pct
        lignes_tbl.append(row)

    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Poste Budgétaire", "largeur": 68.0, "align": "left"},
            {"titre": "Prévu", "largeur": 26.0, "align": "right"},
            {"titre": "Réalisé", "largeur": 26.0, "align": "right"},
            {"titre": "Écart", "largeur": 26.0, "align": "right"},
            {"titre": "% Conso", "largeur": 38.0, "align": "right"},
        ],
        lignes=lignes_tbl,
        taille_pt=7.8,
        message_vide="Aucun budget prévisionnel saisi pour cet exercice.",
    )

    # Synthèse des révisions budgétaires (Initial vs Révisé) & Alignement Trésorerie
    from modules.analyse.budget_data import (
        calculer_resume_revisions_budget,
        controler_alignement_budget_tresorerie,
    )

    rev = calculer_resume_revisions_budget(annee)
    ctrl_treso = controler_alignement_budget_tresorerie(
        annee=annee, date_debut=date_debut, date_fin=date_fin
    )
    lignes_rev = [
        {
            "valeurs": [
                "Échéanciers d'abonnements intégrés",
                f"{ctrl_treso['nb_echeances_controlees']} échéance(s)",
                "OK" if ctrl_treso["nb_abonnements_actifs_sans_echeances"] == 0 else "ALERTE",
                f"{ctrl_treso['nb_abonnements_actifs_sans_echeances']} abonnement(s) actif(s) sans échéance"
                if ctrl_treso["nb_abonnements_actifs_sans_echeances"] > 0
                else "Synchronisation automatique active",
            ],
            "style": "normal",
            "badge_col": 2,
            "badge_type": "ok" if ctrl_treso["nb_abonnements_actifs_sans_echeances"] == 0 else "alerte",
        },
        {
            "valeurs": [
                "Révisions en cours d'année (Initial vs Révisé)",
                formater_euros(rev["impact_flux_ajustements"], signe=True),
                "INFO",
                f"{rev['nb_ajustements']} ajust. ponctuel(s), {rev['nb_transferts']} transfert(s) "
                f"(Flux initial {formater_euros(rev['flux_initial_annuel'], signe=True)} -> "
                f"Révisé {formater_euros(rev['flux_revise_annuel'], signe=True)})",
            ],
            "style": "normal",
            "badge_col": 2,
            "badge_type": "info",
        },
        {
            "valeurs": [
                "Alignement Budget <-> Trésorerie réelle",
                formater_euros(ctrl_treso["ecart_bouclage_treso"], signe=True),
                "OK" if ctrl_treso["est_aligne"] else "ALERTE",
                "Bouclage conforme (0 anomalie d'échéancier)"
                if ctrl_treso["est_aligne"]
                else f"{len(ctrl_treso['anomalies_echeances'])} anomalie(s) d'échéancier détectée(s)",
            ],
            "style": "normal",
            "badge_col": 2,
            "badge_type": "ok" if ctrl_treso["est_aligne"] else "alerte",
        },
    ]
    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Contrôle & Révisions Budgétaires", "largeur": 62.0, "align": "left"},
            {"titre": "Valeur / Écart", "largeur": 28.0, "align": "right"},
            {"titre": "Statut", "largeur": 20.0, "align": "center"},
            {"titre": "Observation", "largeur": 74.0, "align": "left"},
        ],
        lignes=lignes_rev,
        taille_pt=7.5,
    )


def _rendre_section_ratios(layout: LiasseLayout, ratios: dict) -> None:
    """Section 6 : Tableau d'analyse financière et ratios XML."""
    layout.ajouter_titre_section(
        "6. TABLEAU D'ANALYSE FINANCIÈRE & RATIOS",
        sous_titre=ratios.get("sous_titre", ""),
        nouvelle_page=False,
    )
    lignes = []
    for sec in ratios.get("sections", []):
        lignes.append({"valeurs": [sec["libelle"]], "style": "section"})
        for r in sec["ratios"]:
            st = r["statut"]
            btype = "ok" if st == "OK" else ("alerte" if st == "ALERTE" else "info")
            lignes.append(
                {
                    "valeurs": [
                        r["libelle"],
                        r["valeur_formatee"],
                        r["seuil_formate"],
                        st,
                        r["note"],
                    ],
                    "style": "normal",
                    "badge_col": 3,
                    "badge_type": btype,
                }
            )
    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Indicateur", "largeur": 62.0, "align": "left"},
            {"titre": "Valeur", "largeur": 22.0, "align": "right"},
            {"titre": "Seuil cible", "largeur": 24.0, "align": "center"},
            {"titre": "Statut", "largeur": 18.0, "align": "center"},
            {"titre": "Observation", "largeur": 58.0, "align": "left"},
        ],
        lignes=lignes,
        taille_pt=7.6,
    )


def _rendre_section_annexes(
    layout: LiasseLayout,
    annee: int,
    date_debut: str,
    date_fin: str,
    date_fin_dt: date,
    fin: dict,
) -> None:
    """Section 7 : Annexes comptables (Immos, Échéances Créances/Dettes/Prêts, Tiers, Flux)."""
    layout.ajouter_titre_section(
        "7. ANNEXES COMPTABLES",
        sous_titre="Immobilisations, Échéances (Créances, Dettes & Emprunts), Tiers et Flux de trésorerie",
        nouvelle_page=True,
    )

    # --- 7.1 Immobilisations et Amortissements ---
    layout.ajouter_sous_titre("7.1. Tableau des Immobilisations et Amortissements")
    immos = lister_immobilisations()
    lignes_immo = []
    tot_brute = tot_ant = tot_dot = tot_vnc = ZERO_DECIMAL
    for im in immos:
        dt_acq = _date_fr_vers_date(im.get("date_acquisition"))
        if dt_acq and dt_acq > date_fin_dt:
            continue
        plan = lister_plan_amortissement(im["id_immo"])
        val_brute = arrondir_decimal(im["valeur_origine"])
        amort_ant = ZERO_DECIMAL
        dot_n = ZERO_DECIMAL
        for p in plan:
            if p.get("statut") == "ANNULE":
                continue
            an_p = int(p["annee_exercice"])
            if an_p < annee:
                amort_ant += arrondir_decimal(p["montant_annuite"])
            elif an_p == annee:
                dot_n += arrondir_decimal(p["montant_annuite"])
        vnc = arrondir_decimal(max(ZERO_DECIMAL, val_brute - amort_ant - dot_n))
        tot_brute += val_brute
        tot_ant += amort_ant
        tot_dot += dot_n
        tot_vnc += vnc
        lignes_immo.append(
            {
                "valeurs": [
                    f"{im['libelle']} ({im['id_compte_immo']})",
                    im["date_acquisition"],
                    formater_euros(val_brute),
                    formater_euros(amort_ant),
                    formater_euros(dot_n),
                    formater_euros(vnc),
                ],
                "style": "normal",
            }
        )
    if lignes_immo:
        lignes_immo.append(
            {
                "valeurs": [
                    "TOTAL IMMOBILISATIONS",
                    "-",
                    formater_euros(tot_brute),
                    formater_euros(tot_ant),
                    formater_euros(tot_dot),
                    formater_euros(tot_vnc),
                ],
                "style": "total",
            }
        )
    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Actif / Compte", "largeur": 62.0, "align": "left"},
            {"titre": "Date acq.", "largeur": 22.0, "align": "center"},
            {"titre": "Valeur Brute", "largeur": 25.0, "align": "right"},
            {"titre": "Amort. Ant.", "largeur": 25.0, "align": "right"},
            {"titre": f"Dotation {annee}", "largeur": 25.0, "align": "right"},
            {"titre": "VNC", "largeur": 25.0, "align": "right"},
        ],
        lignes=lignes_immo,
        taille_pt=7.6,
        message_vide="Aucune immobilisation corporelle enregistrée.",
    )
    conc_immo = controler_concordance_actif(annee)
    if conc_immo and not conc_immo.get("est_conforme", True):
        layout.ajouter_paragraphe(
            f"Note concordance actif : écart détecté sur {conc_immo.get('nb_anomalies', 0)} compte(s) d'immobilisation.",
            police="HI",
            taille_pt=7.5,
            couleur=COULEUR_ORANGE,
        )

    # --- 7.2 État des Échéances (Créances/Dettes Classe 4 + Emprunts 16*) ---
    layout.ajouter_sous_titre("7.2. État des Échéances des Créances, Dettes & Emprunts")
    ech_tiers = lister_echeancier_global(annee)
    try:
        dt_plus_1an = date(date_fin_dt.year + 1, date_fin_dt.month, date_fin_dt.day)
    except ValueError:
        dt_plus_1an = date(date_fin_dt.year + 1, date_fin_dt.month, 28)

    cre_ech = cre_m1 = cre_p1 = cre_sans = ZERO_DECIMAL
    det_ech = det_m1 = det_p1 = det_sans = ZERO_DECIMAL
    for item in ech_tiers:
        # Filtre les opérations postérieures à date_fin
        dt_op = _date_fr_vers_date(item.get("date_op"))
        if dt_op and dt_op > date_fin_dt:
            continue
        reste = arrondir_decimal(item.get("reste_a_lettrer", ZERO_DECIMAL))
        if reste <= ZERO_DECIMAL:
            continue
        sens = item.get("sens", "D")
        dt_ech = _date_fr_vers_date(item.get("date_echeance"))
        if sens == "D":  # Créance
            if dt_ech is None:
                cre_sans += reste
            elif dt_ech <= date_fin_dt:
                cre_ech += reste
            elif dt_ech <= dt_plus_1an:
                cre_m1 += reste
            else:
                cre_p1 += reste
        else:  # Dette
            if dt_ech is None:
                det_sans += reste
            elif dt_ech <= date_fin_dt:
                det_ech += reste
            elif dt_ech <= dt_plus_1an:
                det_m1 += reste
            else:
                det_p1 += reste

    lignes_ech = [
        {"valeurs": ["CRÉANCES & DETTES TIERS (CLASSE 4)"], "style": "section"},
        {
            "valeurs": [
                "Créances clients & tiers (débiteurs)",
                formater_euros(cre_ech),
                formater_euros(cre_m1),
                formater_euros(cre_p1),
                formater_euros(cre_sans),
                formater_euros(cre_ech + cre_m1 + cre_p1 + cre_sans),
            ],
            "style": "normal",
        },
        {
            "valeurs": [
                "Dettes fournisseurs & tiers (créditeurs)",
                formater_euros(det_ech),
                formater_euros(det_m1),
                formater_euros(det_p1),
                formater_euros(det_sans),
                formater_euros(det_ech + det_m1 + det_p1 + det_sans),
            ],
            "style": "normal",
        },
    ]

    emprunts = _extraire_echeances_emprunts_16(annee, date_fin_dt)
    if emprunts:
        lignes_ech.append({"valeurs": ["EMPRUNTS & ÉCHÉANCIERS DE PRÊTS (COMPTES 16*)"], "style": "section"})
        tot_emp_m1 = tot_emp_p1 = tot_emp_crd = ZERO_DECIMAL
        for emp in emprunts:
            tot_emp_m1 += emp["moins_1an"]
            tot_emp_p1 += emp["plus_1an"]
            tot_emp_crd += emp["crd"]
            suffixe = (
                f" ({emp['nb_echeances']} éch. <1 an)"
                if emp["a_echeancier"]
                else " (sans échéancier)"
            )
            lignes_ech.append(
                {
                    "valeurs": [
                        f"{emp['id_compte']} - {emp['libelle']}{suffixe}",
                        "-",
                        formater_euros(emp["moins_1an"]),
                        formater_euros(emp["plus_1an"]),
                        "-",
                        formater_euros(emp["crd"]),
                    ],
                    "style": "normal",
                }
            )
        lignes_ech.append(
            {
                "valeurs": [
                    "TOTAL EMPRUNTS (CAPITAL RESTANT DÛ)",
                    "-",
                    formater_euros(tot_emp_m1),
                    formater_euros(tot_emp_p1),
                    "-",
                    formater_euros(tot_emp_crd),
                ],
                "style": "sous_total",
            }
        )

    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Catégorie / Emprunt", "largeur": 64.0, "align": "left"},
            {"titre": "Échues", "largeur": 22.0, "align": "right"},
            {"titre": "<= 1 an", "largeur": 24.0, "align": "right"},
            {"titre": "> 1 an", "largeur": 24.0, "align": "right"},
            {"titre": "Sans éch.", "largeur": 24.0, "align": "right"},
            {"titre": "Total", "largeur": 26.0, "align": "right"},
        ],
        lignes=lignes_ech,
        taille_pt=7.5,
    )

    # --- 7.3 État des Tiers (Soldes ouverts cl. 4 + Top volumes cl. 4/6/7) ---
    layout.ajouter_sous_titre("7.3. État des Tiers (Soldes ouverts & Top volumes de la période)")
    tiers_cl4 = [
        t
        for t in lister_tiers_avec_soldes(annee)
        if abs(arrondir_decimal(t.get("solde", 0.0))) >= Decimal("0.01")
    ]
    lignes_t4 = [
        {
            "valeurs": [
                f"{t['id_tiers']} - {t['nom']}",
                t.get("type_tiers", "-"),
                formater_euros(t.get("total_debit", 0.0)),
                formater_euros(t.get("total_credit", 0.0)),
                formater_euros(t.get("solde", 0.0), signe=True),
            ],
            "style": "normal",
        }
        for t in tiers_cl4
    ]
    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Tiers Classe 4 (Solde non nul)", "largeur": 74.0, "align": "left"},
            {"titre": "Type", "largeur": 26.0, "align": "center"},
            {"titre": "Total Débit", "largeur": 28.0, "align": "right"},
            {"titre": "Total Crédit", "largeur": 28.0, "align": "right"},
            {"titre": "Solde Net", "largeur": 28.0, "align": "right"},
        ],
        lignes=lignes_t4,
        taille_pt=7.6,
        message_vide="Aucun tiers de classe 4 avec un solde ouvert sur l'exercice.",
    )

    partenaires = lister_synthese_partenaires(
        annee=annee, date_debut=date_debut, date_fin=date_fin
    )
    partenaires_tries = sorted(
        [
            p
            for p in partenaires
            if (arrondir_decimal(p.get("total_debit", 0)) + arrondir_decimal(p.get("total_credit", 0)))
            >= Decimal("0.01")
        ],
        key=lambda x: arrondir_decimal(x.get("total_debit", 0))
        + arrondir_decimal(x.get("total_credit", 0)),
        reverse=True,
    )[:15]
    lignes_top = [
        {
            "valeurs": [
                p["nom"],
                str(p.get("nb_mouvements", 0)),
                formater_euros(p.get("total_debit", 0)),
                formater_euros(p.get("total_credit", 0)),
                formater_euros(
                    arrondir_decimal(p.get("total_debit", 0))
                    + arrondir_decimal(p.get("total_credit", 0))
                ),
            ],
            "style": "normal",
        }
        for p in partenaires_tries
    ]
    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Top 15 Partenaires (Classes 4, 6 & 7)", "largeur": 76.0, "align": "left"},
            {"titre": "Nb Mvts", "largeur": 18.0, "align": "right"},
            {"titre": "Total Débit", "largeur": 30.0, "align": "right"},
            {"titre": "Total Crédit", "largeur": 30.0, "align": "right"},
            {"titre": "Volume Cumulé", "largeur": 30.0, "align": "right"},
        ],
        lignes=lignes_top,
        taille_pt=7.6,
        message_vide="Aucun volume de partenaire enregistré sur la période.",
    )

    # --- 7.4 Tableau de Flux de Trésorerie ---
    layout.ajouter_sous_titre("7.4. Tableau de Flux de Trésorerie (Financement)")
    lignes_flux = []
    for lg in fin.get("lignes", []):
        if lg["type"] == "section":
            lignes_flux.append({"valeurs": [lg["libelle"]], "style": "section"})
            continue
        style = (
            "total"
            if lg.get("niveau") == "final"
            else ("sous_total" if lg["type"] == "total" else "normal")
        )
        lignes_flux.append(
            {"valeurs": [lg["libelle"], formater_euros(lg["montant"])], "style": style}
        )
    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Rubrique de Flux", "largeur": 144.0, "align": "left"},
            {"titre": "Montant", "largeur": 40.0, "align": "right"},
        ],
        lignes=lignes_flux,
        taille_pt=7.8,
    )


def _rendre_tableau_balance(layout: LiasseLayout, sous_titre: str, lignes_bal: list[dict]) -> None:
    """Rend une balance générale 6 colonnes (en Paysage)."""
    layout.ajouter_sous_titre(sous_titre)
    lignes = []
    tot_d = tot_c = tot_sd = tot_sc = ZERO_DECIMAL
    for lg in lignes_bal:
        d = arrondir_decimal(lg["total_debit"])
        c = arrondir_decimal(lg["total_credit"])
        sd = arrondir_decimal(lg["solde_debiteur"])
        sc = arrondir_decimal(lg["solde_crediteur"])
        tot_d += d
        tot_c += c
        tot_sd += sd
        tot_sc += sc
        lignes.append(
            {
                "valeurs": [
                    str(lg["id_compte"]),
                    str(lg["libelle"]),
                    formater_euros(d),
                    formater_euros(c),
                    formater_euros(sd) if sd != ZERO_DECIMAL else "-",
                    formater_euros(sc) if sc != ZERO_DECIMAL else "-",
                ],
                "style": "normal",
            }
        )
    if lignes:
        lignes.append(
            {
                "valeurs": [
                    "TOTAL",
                    f"{len(lignes_bal)} compte(s) mouvementé(s)",
                    formater_euros(tot_d),
                    formater_euros(tot_c),
                    formater_euros(tot_sd),
                    formater_euros(tot_sc),
                ],
                "style": "total",
            }
        )
    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Compte", "largeur": 22.0, "align": "center"},
            {"titre": "Libellé du compte", "largeur": 115.0, "align": "left"},
            {"titre": "Total Débit", "largeur": 33.0, "align": "right"},
            {"titre": "Total Crédit", "largeur": 33.0, "align": "right"},
            {"titre": "Solde Débiteur", "largeur": 34.0, "align": "right"},
            {"titre": "Solde Créditeur", "largeur": 34.0, "align": "right"},
        ],
        lignes=lignes,
        taille_pt=7.6,
        hauteur_ligne_base=4.8,
        message_vide="Aucun compte mouvementé sur la période.",
    )


def _rendre_section_balances(
    layout: LiasseLayout,
    annee: int,
    date_debut: str,
    date_fin: str,
    est_cloture: bool,
) -> None:
    """Section 8 : Balances générales avant et après détermination du résultat (Paysage)."""
    layout.ajouter_titre_section(
        "8. BALANCES COMPTABLES GÉNÉRALES",
        sous_titre=f"Comptes imputables mouvementés du {date_debut} au {date_fin}",
        nouvelle_page=True,
        paysage=True,
    )

    # 8.1 Balance avant détermination du résultat
    archive = _charger_archive_cloture(annee) if est_cloture else None
    if archive is not None:
        bal_avant = archive
    else:
        brut_avant, _ = obtenir_donnees_balance(
            date_debut=date_debut,
            date_fin=date_fin,
            exclure_cloture=True,
            annee=annee,
        )
        bal_avant = [
            {
                "id_compte": r[0],
                "libelle": r[1],
                "total_debit": r[2],
                "total_credit": r[3],
                "solde_debiteur": r[4],
                "solde_crediteur": r[5],
            }
            for r in brut_avant
            if r[7] == 0  # est_racine == 0 (comptes imputables 5 chiffres)
        ]

    _rendre_tableau_balance(
        layout, "8.1. Balance Générale avant détermination du résultat", bal_avant
    )

    # 8.2 Balance après détermination du résultat
    if est_cloture:
        brut_apres, _ = obtenir_donnees_balance(
            date_debut=date_debut,
            date_fin=date_fin,
            exclure_cloture=False,
            annee=annee,
        )
        bal_apres = [
            {
                "id_compte": r[0],
                "libelle": r[1],
                "total_debit": r[2],
                "total_credit": r[3],
                "solde_debiteur": r[4],
                "solde_crediteur": r[5],
            }
            for r in brut_apres
            if r[7] == 0
        ]
        titre_apres = "8.2. Balance Générale après détermination du résultat (clôture)"
    else:
        bal_apres = _simuler_balance_apres_resultat(bal_avant)
        titre_apres = (
            "8.2. Balance Générale simulée après affectation du résultat (classes 6 & 7 soldées)"
        )

    _rendre_tableau_balance(layout, titre_apres, bal_apres)


def _rendre_section_controles(
    layout: LiasseLayout,
    annee: int,
    date_fin_dt: date,
    controles_res: list[dict],
    controles_actifs: list[dict],
) -> None:
    """Section 9 : Rapport complet des contrôles comptables (VALIDÉ / ANOMALIE)."""
    layout.ajouter_titre_section(
        "9. RAPPORT DES CONTRÔLES COMPTABLES",
        sous_titre=f"Audit automatisé à la date du {date_fin_dt.strftime('%d/%m/%Y')} (configuration tableau_bord.xml)",
        nouvelle_page=True,
        paysage=False,
    )

    anomalies_par_id: dict[str, list[dict]] = {}
    for anom in controles_res:
        cid = anom.get("controle_id") or anom.get("id_controle") or "autre"
        anomalies_par_id.setdefault(cid, []).append(anom)

    descriptions = {c["id"]: c["description"] for c in lister_controles_disponibles()}

    lignes = []
    for ctrl in controles_actifs:
        cid = ctrl["id"]
        anoms = anomalies_par_id.get(cid, [])
        nom = descriptions.get(cid, cid)
        if not anoms:
            lignes.append(
                {
                    "valeurs": [nom, "Aucune anomalie détectée", "0", "VALIDE"],
                    "style": "normal",
                    "badge_col": 3,
                    "badge_type": "ok",
                }
            )
        else:
            premier = anoms[0]
            titre_a = str(premier.get("titre") or "").strip()
            detail_a = str(premier.get("detail") or premier.get("message") or "").strip()
            texte_a = f"{titre_a} : {detail_a}" if (titre_a and detail_a) else (titre_a or detail_a or "Anomalie détectée")
            resume = (
                texte_a
                if len(anoms) == 1
                else f"{texte_a} (+ {len(anoms) - 1} autre(s))"
            )
            sev = str(premier.get("severite") or "ALERTE").upper()
            btype = "alerte" if sev in ("CRITIQUE", "ALERTE") else "warn"
            lignes.append(
                {
                    "valeurs": [nom, resume, str(len(anoms)), "ANOMALIE"],
                    "style": "normal",
                    "badge_col": 3,
                    "badge_type": btype,
                }
            )

    layout.dessiner_tableau(
        colonnes=[
            {"titre": "Contrôle comptable", "largeur": 64.0, "align": "left"},
            {"titre": "Constat / Détail", "largeur": 84.0, "align": "left"},
            {"titre": "Nb", "largeur": 12.0, "align": "right"},
            {"titre": "Statut", "largeur": 24.0, "align": "center"},
        ],
        lignes=lignes,
        taille_pt=7.5,
        message_vide="Aucun contrôle actif dans config/tableau_bord.xml.",
    )

    # Sous-tableau détaillé de toutes les anomalies relevées (si > 0)
    if controles_res:
        layout.ajouter_sous_titre(
            f"Détail complet des {len(controles_res)} anomalie(s) relevée(s)"
        )
        lignes_det = []
        for anom in controles_res:
            sev = str(anom.get("severite") or "ALERTE").upper()
            btype = "alerte" if sev == "CRITIQUE" else ("warn" if sev == "ALERTE" else "info")
            lignes_det.append(
                {
                    "valeurs": [
                        sev,
                        str(anom.get("compte") or "-"),
                        str(anom.get("titre") or anom.get("controle_id") or ""),
                        str(anom.get("detail") or anom.get("message") or ""),
                    ],
                    "style": "normal",
                    "badge_col": 0,
                    "badge_type": btype,
                }
            )
        layout.dessiner_tableau(
            colonnes=[
                {"titre": "Sévérité", "largeur": 22.0, "align": "center"},
                {"titre": "Compte", "largeur": 18.0, "align": "center"},
                {"titre": "Anomalie", "largeur": 54.0, "align": "left"},
                {"titre": "Détail", "largeur": 90.0, "align": "left"},
            ],
            lignes=lignes_det,
            taille_pt=7.4,
        )


def _purger_liasses_intermediaires(dossier: str, max_conserves: int) -> int:
    """Ne conserve que les `max_conserves` plus récentes liasses intermédiaires PDF.

    Ne touche strictement qu'aux fichiers `Liasse_Intermediaire_*.pdf` dans `dossier`
    (n'altère ni les CSV, ni les rééditions de clôture, ni SAV_Cloture).
    """
    if max_conserves <= 0 or not dossier or not os.path.isdir(dossier):
        return 0
    candidats: list[tuple[float, str, str]] = []
    try:
        for nom in os.listdir(dossier):
            if nom.startswith("Liasse_Intermediaire_") and nom.endswith(".pdf"):
                chemin = os.path.join(dossier, nom)
                if os.path.isfile(chemin):
                    candidats.append((os.path.getmtime(chemin), nom, chemin))
    except OSError:
        return 0

    candidats.sort(key=lambda t: (t[0], t[1]), reverse=True)
    nb_supprimes = 0
    for _, _, chemin in candidats[max_conserves:]:
        try:
            os.remove(chemin)
            nb_supprimes += 1
        except OSError:
            pass
    return nb_supprimes


def _calculer_sha256_fichier(chemin: str) -> str:
    """Calcule l'empreinte SHA-256 hexadécimale d'un fichier."""
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(65536), b""):
            h.update(bloc)
    return h.hexdigest()


def _sanctuariser_liasse_cloture(chemin_pdf: str) -> str:
    """Génère l'empreinte .sha256 compagnon et verrouille le PDF de clôture en lecture seule (0444)."""
    empreinte = _calculer_sha256_fichier(chemin_pdf)
    chemin_sha = f"{chemin_pdf}.sha256"
    with open(chemin_sha, "w", encoding="utf-8") as f:
        f.write(f"{empreinte}  {os.path.basename(chemin_pdf)}\n")
    try:
        os.chmod(chemin_pdf, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        os.chmod(chemin_sha, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except OSError:
        pass
    return empreinte


def verifier_integrite_liasse_cloture(chemin_pdf: str) -> tuple[bool, str]:
    """Vérifie l'intégrité d'une liasse de clôture face à son empreinte .sha256."""
    if not os.path.isfile(chemin_pdf):
        return False, "Fichier PDF introuvable."
    chemin_sha = f"{chemin_pdf}.sha256"
    if not os.path.isfile(chemin_sha):
        return False, "Fichier d'empreinte .sha256 absent."
    try:
        with open(chemin_sha, "r", encoding="utf-8") as f:
            attendu = f.readline().strip().split()[0].lower()
        actuel = _calculer_sha256_fichier(chemin_pdf).lower()
        if actuel == attendu:
            return True, f"Intégrité SHA-256 vérifiée ({actuel[:12]}...)."
        return False, "Empreinte SHA-256 non conforme : le fichier PDF a été modifié."
    except Exception as exc:
        return False, f"Erreur de vérification SHA-256 : {exc}"


def generer_liasse_pdf(
    annee: int,
    mois: int = 12,
    est_cloture: bool = False,
    sections: list[str] | None = None,
    chemin_sortie: str | None = None,
    inclure_comparatif_n1: bool = True,
) -> tuple[bool, str, dict]:
    """Point d'entrée unique de génération de la liasse PDF (Intermédiaire ou Clôture).

    Règles métier appliquées :
    - Fin de période toujours calée sur le dernier jour du mois sélectionné (cumul 01/01 -> fin mois).
    - Mode Clôture (est_cloture=True) : réservé aux exercices clôturés (est_cloture=1 en BDD),
      couvre obligatoirement 01/01 -> 31/12 sans filigrane.
    - Mode Intermédiaire (est_cloture=False) : autorisé sur exercice ouvert même si des
      rapprochements restent en cours ; filigrane diagonal sur chaque page.
    """
    an = int(annee)
    existe, ex_cloture_bdd = _exercice_existe_et_etat(an)
    if not existe:
        return False, f"L'exercice {an} n'existe pas en base de données.", {}

    if est_cloture:
        if not ex_cloture_bdd:
            return (
                False,
                f"Impossible d'éditer une liasse définitive : l'exercice {an} n'est pas clôturé.",
                {},
            )
        mois_eff = 12
        sections_eff = list(PROFILS_LIASSE["complet"])
    else:
        mois_eff = int(mois)
        sections_eff = (
            list(sections) if sections else list(PROFILS_LIASSE["complet"])
        )

    date_debut, date_fin, date_fin_dt = calculer_bornes_fin_de_mois(an, mois_eff)
    horodatage = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    # Chargement mutualisé des états financiers (source de vérité unique)
    mouvements_n = charger_mouvements_exercice(an)
    bilan = calculer_bilan(an, date_debut=date_debut, date_fin=date_fin, mouvements=mouvements_n)
    cr = calculer_compte_resultat(an, date_debut=date_debut, date_fin=date_fin, mouvements=mouvements_n)
    fin = calculer_tableau_financement(an, date_debut=date_debut, date_fin=date_fin, mouvements=mouvements_n)
    budget = calculer_suivi_budget(an, date_debut=date_debut, date_fin=date_fin, prorata_jours=False)

    # Comparatif N-1 si l'exercice précédent existe en base
    bilan_n1 = None
    cr_n1 = None
    if inclure_comparatif_n1:
        existe_n1, _ = _exercice_existe_et_etat(an - 1)
        if existe_n1:
            mvts_n1 = charger_mouvements_exercice(an - 1)
            bilan_n1 = calculer_bilan(
                an - 1, date_debut=f"01/01/{an - 1}", date_fin=f"31/12/{an - 1}", mouvements=mvts_n1
            )
            d_deb_n1, d_fin_n1, _ = calculer_bornes_fin_de_mois(an - 1, mois_eff)
            cr_n1 = calculer_compte_resultat(
                an - 1, date_debut=d_deb_n1, date_fin=d_fin_n1, mouvements=mvts_n1
            )

    # Ratios XML
    ctx_ratios = _construire_contexte_ratios(bilan, cr, fin, budget)
    ratios = calculer_ratios_financiers(
        an, date_debut=date_debut, date_fin=date_fin, contexte_etats=ctx_ratios, mouvements=mouvements_n
    )

    # Contrôles comptables actifs
    cfg_tdb = charger_config_tableau_bord_xml()
    controles_actifs = [c for c in cfg_tdb.get("controles", []) if c.get("actif", True)]
    controles_res = executer_controles_comptables(
        annee=an, date_ref=date_fin_dt, config_controles=controles_actifs
    )

    # Paramètres locaux (entité, dirigeant, directeur financier) & version logiciel
    cfg_locale = charger_parametres_locaux()
    infos_version = obtenir_infos_version()
    nom_entite = str(cfg_locale.get("liasse_entite") or "Comptabilité Personnelle").strip()

    # Configuration de la mise en page PDF
    titre_doc = (
        f"{nom_entite} - LIASSE DE CLÔTURE {an}"
        if est_cloture
        else f"{nom_entite} - LIASSE INTERMÉDIAIRE {NOMS_MOIS_FR[mois_eff].upper()} {an}"
    )
    sous_titre_entete = (
        f"CLÔTURE DE L'EXERCICE {an} (01/01/{an} - 31/12/{an})"
        if est_cloture
        else f"Arrêté cumulé au {date_fin} (Document non définitif)"
    )
    pied_gauche = (
        f"{NOM_LOGICIEL} {infos_version.get('version', '')} | Extraction SQL : {horodatage} | "
        f"{'Clôture officielle' if est_cloture else 'Situation intermédiaire'}"
    )

    layout = LiasseLayout(
        titre_doc=titre_doc,
        sous_titre_entete=sous_titre_entete,
        pied_gauche=pied_gauche,
        filigrane=None if est_cloture else FILIGRANE_INTERMEDIAIRE,
    )

    # Page 1 : Page de garde professionnelle (logo, entité, version, signatures)
    _rendre_page_de_garde(
        layout=layout,
        annee=an,
        mois=mois_eff,
        date_debut=date_debut,
        date_fin=date_fin,
        est_cloture=est_cloture,
        horodatage=horodatage,
        nb_anomalies=len(controles_res),
        nb_controles_total=len(controles_actifs),
        cfg_locale=cfg_locale,
        infos_version=infos_version,
    )

    if "synthese" in sections_eff:
        _rendre_section_synthese(
            layout,
            an,
            mois_eff,
            date_debut,
            date_fin,
            est_cloture,
            horodatage,
            bilan,
            cr,
            fin,
            budget,
            nb_anomalies=len(controles_res),
            nb_controles_total=len(controles_actifs),
        )
    if "banque" in sections_eff:
        _rendre_section_banque(layout, an, date_fin, est_cloture)
    if "bilan" in sections_eff:
        _rendre_section_bilan(layout, an, date_fin, bilan, bilan_n1)
    if "compte_resultat" in sections_eff:
        _rendre_section_compte_resultat(layout, an, date_debut, date_fin, cr, cr_n1)
    if "budget" in sections_eff:
        _rendre_section_budget(layout, an, date_debut, date_fin, budget)
    if "ratios" in sections_eff:
        _rendre_section_ratios(layout, ratios)
    if "annexes" in sections_eff:
        _rendre_section_annexes(layout, an, date_debut, date_fin, date_fin_dt, fin)
    if "balances" in sections_eff:
        _rendre_section_balances(layout, an, date_debut, date_fin, est_cloture)
    if "controles" in sections_eff:
        _rendre_section_controles(layout, an, date_fin_dt, controles_res, controles_actifs)

    doc = layout.finaliser()

    # Détermination du chemin de sortie par défaut (séparation Exports_Analyse vs SAV_Cloture)
    est_reedition_cloture = False
    sanctuariser = False
    nb_purges = 0
    chemin_personnalise = bool(chemin_sortie)

    if not chemin_sortie:
        horo_fic = datetime.now().strftime("%Y%m%d_%H%M%S")
        if est_cloture:
            dossier_cloture = obtenir_dossier_sav_cloture(cfg_locale)
            os.makedirs(dossier_cloture, exist_ok=True)
            chemin_officiel = os.path.join(dossier_cloture, f"Liasse_Cloture_{an}.pdf")
            if os.path.exists(chemin_officiel):
                # L'original de clôture reste intact : la réédition est enregistrée dans Exports_Analyse
                dossier_exp = obtenir_dossier_exports_analyse(cfg_locale)
                os.makedirs(dossier_exp, exist_ok=True)
                chemin_sortie = os.path.join(
                    dossier_exp, f"Liasse_Cloture_{an}_reedition_{horo_fic}.pdf"
                )
                est_reedition_cloture = True
            else:
                chemin_sortie = chemin_officiel
                sanctuariser = True
        else:
            dossier_exp = obtenir_dossier_exports_analyse(cfg_locale)
            os.makedirs(dossier_exp, exist_ok=True)
            chemin_sortie = os.path.join(
                dossier_exp, f"Liasse_Intermediaire_{an}_{mois_eff:02d}_{horo_fic}.pdf"
            )
    else:
        parent = os.path.dirname(os.path.abspath(chemin_sortie))
        if parent:
            os.makedirs(parent, exist_ok=True)

    doc.enregistrer(chemin_sortie)

    empreinte_sha = ""
    if sanctuariser:
        empreinte_sha = _sanctuariser_liasse_cloture(chemin_sortie)
    elif not est_cloture and not chemin_personnalise:
        max_conserves = int(
            cfg_locale.get("retention_liasses_intermediaires", RETENTION_LIASSES_DEFAUT)
        )
        nb_purges = _purger_liasses_intermediaires(
            os.path.dirname(chemin_sortie), max_conserves
        )

    try:
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "ANALYSE",
            "EDITION_LIASSE_PDF",
            f"Liasse {'clôture (réédition)' if est_reedition_cloture else ('clôture' if est_cloture else f'intermédiaire ({mois_eff:02d}/{an})')} -> {os.path.basename(chemin_sortie)} ({len(doc.pages)} p.)",
            annee=an,
        )
    except Exception:
        pass

    meta = {
        "chemin": chemin_sortie,
        "nb_pages": len(doc.pages),
        "annee": an,
        "mois": mois_eff,
        "date_debut": date_debut,
        "date_fin": date_fin,
        "est_cloture": est_cloture,
        "est_reedition": est_reedition_cloture,
        "sanctuarisee": sanctuariser,
        "sha256": empreinte_sha,
        "nb_intermediaires_purges": nb_purges,
        "nb_anomalies": len(controles_res),
    }
    if est_reedition_cloture:
        msg_ok = (
            f"Réédition PDF générée ({len(doc.pages)} p.) : {chemin_sortie} "
            f"(original SAV_Cloture préservé)"
        )
    elif sanctuariser:
        msg_ok = (
            f"Liasse PDF de clôture sanctuarisée ({len(doc.pages)} p., lecture seule + SHA-256) : "
            f"{chemin_sortie}"
        )
    else:
        suffixe_purge = f" ({nb_purges} ancien(s) purgé(s))" if nb_purges > 0 else ""
        msg_ok = f"Liasse PDF générée ({len(doc.pages)} page(s)) : {chemin_sortie}{suffixe_purge}"
    return True, msg_ok, meta
