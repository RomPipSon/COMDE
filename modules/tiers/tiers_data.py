# === DÉBUT MORCEAU 1/4 : IMPORTS, COMPTES CLASSE 4 & FICHE TIERS ===
from datetime import datetime

import core.session as session
from core.bdd import exercice_est_cloture, get_connection


def lister_comptes_classe_4_disponibles(annee: int | None = None) -> list[dict]:
    """Liste les comptes imputables (5 chiffres) de classe 4 existants dans le plan de comptes."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT
                p.id_compte,
                p.libelle,
                p.sens_naturel,
                t.id_tiers AS deja_tiers,
                t.nom AS nom_tiers
            FROM plan_de_comptes p
            LEFT JOIN tiers t ON p.id_compte = t.id_tiers
            WHERE p.annee = ? AND p.classe_pcg = 4 AND p.est_racine = 0
            ORDER BY p.id_compte ASC;
            """,
            (ex_cible,),
        )
        return [dict(r) for r in cursor.fetchall()]
    finally:
        conn.close()


def synchroniser_tiers_depuis_plan(annee: int | None = None) -> tuple[int, str]:
    """Crée automatiquement tous les tiers manquants à partir des comptes imputables de classe 4 du plan."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT p.id_compte, p.libelle
            FROM plan_de_comptes p
            LEFT JOIN tiers t ON p.id_compte = t.id_tiers
            WHERE p.annee = ? AND p.classe_pcg = 4 AND p.est_racine = 0 AND t.id_tiers IS NULL
            ORDER BY p.id_compte ASC;
            """,
            (ex_cible,),
        )
        manquants = cursor.fetchall()
        if not manquants:
            return 0, "Tous les comptes de classe 4 sont déjà rattachés à un tiers."

        nb_crees = 0
        for r in manquants:
            code = r["id_compte"].strip()
            nom = " ".join(str(r["libelle"] or "").split()) or f"Tiers {code}"
            if code.startswith("40"):
                t_tiers = "FOURNISSEUR"
            elif code.startswith("41"):
                t_tiers = "CLIENT"
            else:
                t_tiers = "AUTRE"

            cursor.execute(
                """
                INSERT INTO tiers (id_tiers, type_tiers, nom, delai_paiement_jours, actif)
                VALUES (?, ?, ?, 30, 1);
                """,
                (code, t_tiers, nom),
            )
            nb_crees += 1

        conn.commit()
        return (
            nb_crees,
            f"{nb_crees} tiers créé(s) automatiquement depuis le plan {ex_cible}.",
        )
    except Exception as e:
        conn.rollback()
        return 0, f"Erreur lors de la synchronisation : {str(e)}"
    finally:
        conn.close()


def creer_ou_maj_tiers(
    id_tiers: str,
    type_tiers: str,
    nom: str,
    adresse: str = "",
    telephone: str = "",
    email: str = "",
    iban: str = "",
    delai_paiement_jours: int = 30,
    notes: str = "",
    actif: int = 1,
    annee: int | None = None,
) -> tuple[bool, str]:
    """Crée ou met à jour un tiers rattaché à un compte imputable de classe 4 déjà existant."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    code = str(id_tiers or "").strip()
    nom_propre = " ".join(str(nom or "").split())
    t_tiers = str(type_tiers or "").strip().upper()

    if len(code) != 5 or not code.isdigit() or not code.startswith("4"):
        return (
            False,
            "Le code tiers doit correspondre à un compte de classe 4 à 5 chiffres.",
        )

    if t_tiers not in ("CLIENT", "FOURNISSEUR", "AUTRE"):
        return False, "Type de tiers invalide (CLIENT, FOURNISSEUR ou AUTRE requis)."

    if not nom_propre:
        return False, "Le nom ou la raison sociale du tiers est obligatoire."

    if delai_paiement_jours < 0:
        return False, "Le délai de paiement ne peut pas être négatif."

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT est_racine FROM plan_de_comptes
            WHERE id_compte = ? AND annee = ?;
            """,
            (code, ex_cible),
        )
        row_cpt = cursor.fetchone()
        if not row_cpt or row_cpt["est_racine"] != 0:
            return (
                False,
                f"REFUS : Le compte {code} n'existe pas (ou n'est pas imputable) dans le plan de comptes {ex_cible}.",
            )

        cursor.execute("SELECT 1 FROM tiers WHERE id_tiers = ?;", (code,))
        existe_tiers = cursor.fetchone() is not None

        if existe_tiers:
            cursor.execute(
                """
                UPDATE tiers
                SET type_tiers = ?, nom = ?, adresse = ?, telephone = ?,
                    email = ?, iban = ?, delai_paiement_jours = ?, notes = ?, actif = ?
                WHERE id_tiers = ?;
                """,
                (
                    t_tiers,
                    nom_propre,
                    adresse.strip(),
                    telephone.strip(),
                    email.strip(),
                    iban.strip(),
                    int(delai_paiement_jours),
                    notes.strip(),
                    1 if actif else 0,
                    code,
                ),
            )
        else:
            cursor.execute(
                """
                INSERT INTO tiers (
                    id_tiers, type_tiers, nom, adresse, telephone,
                    email, iban, delai_paiement_jours, notes, actif
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    code,
                    t_tiers,
                    nom_propre,
                    adresse.strip(),
                    telephone.strip(),
                    email.strip(),
                    iban.strip(),
                    int(delai_paiement_jours),
                    notes.strip(),
                    1 if actif else 0,
                ),
            )

        conn.commit()
        action_txt = "mis à jour" if existe_tiers else "rattaché au compte du plan"
        return True, f"Tiers {code} ({nom_propre}) {action_txt} avec succès."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL lors de l'enregistrement du tiers : {str(e)}"
    finally:
        conn.close()


# === FIN MORCEAU 1/4 : IMPORTS, COMPTES CLASSE 4 & FICHE TIERS ===


# === DÉBUT MORCEAU 2/4 : SOLDES TIERS, DÉTAILS & ÉCHÉANCES ===
def lister_tiers_avec_soldes(
    annee: int | None = None, inclure_inactifs: bool = False
) -> list[dict]:
    """Retourne la liste des tiers avec le reste à émarger (incluant les exercices antérieurs non soldés) et le solde net."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    cursor = conn.cursor()

    filtre_actif = "" if inclure_inactifs else "WHERE t.actif = 1"
    try:
        cursor.execute(
            f"""
            SELECT
                t.id_tiers,
                t.type_tiers,
                t.nom,
                t.telephone,
                t.email,
                t.delai_paiement_jours,
                t.actif,
                COALESCE(SUM(CASE WHEN m_ex.annee = ? THEN m_ex.debit ELSE 0.0 END), 0.0) AS tot_debit,
                COALESCE(SUM(CASE WHEN m_ex.annee = ? THEN m_ex.credit ELSE 0.0 END), 0.0) AS tot_credit,
                COALESCE(SUM(
                    CASE
                        WHEN m_ex.code_lettrage IS NOT NULL AND m_ex.code_lettrage = UPPER(m_ex.code_lettrage) AND m_ex.impute = 0 THEN 0.0
                        WHEN t.type_tiers = 'FOURNISSEUR' AND m_ex.credit > 0 THEN m_ex.credit - m_ex.impute
                        WHEN t.type_tiers != 'FOURNISSEUR' AND m_ex.debit > 0 THEN m_ex.debit - m_ex.impute
                        ELSE 0.0
                    END
                ), 0.0) AS reste_a_emarger,
                COALESCE(SUM(
                    CASE
                        WHEN m_ex.code_lettrage IS NOT NULL AND m_ex.code_lettrage = UPPER(m_ex.code_lettrage) AND m_ex.impute = 0 THEN 0.0
                        WHEN m_ex.debit > 0 THEN m_ex.debit - m_ex.impute
                        WHEN m_ex.credit > 0 THEN -(m_ex.credit - m_ex.impute)
                        ELSE 0.0
                    END
                ), 0.0) AS solde_non_lettre
            FROM tiers t
            LEFT JOIN (
                SELECT
                    o.annee,
                    m.id_compte,
                    m.debit,
                    m.credit,
                    mt.code_lettrage,
                    COALESCE((SELECT SUM(lp.montant_impute) FROM lettrages_partiels lp WHERE lp.id_mouvement = m.id_mouvement), 0.0) AS impute
                FROM mouvements m
                INNER JOIN operations o ON m.id_op = o.id_op
                LEFT JOIN mouvements_tiers mt ON m.id_mouvement = mt.id_mouvement
                WHERE o.annee <= ?
            ) AS m_ex ON t.id_tiers = TRIM(m_ex.id_compte)
            {filtre_actif}
            GROUP BY t.id_tiers, t.type_tiers, t.nom, t.telephone, t.email, t.delai_paiement_jours, t.actif
            ORDER BY t.id_tiers ASC;
            """,
            (ex_cible, ex_cible, ex_cible),
        )
        resultats = []
        for r in cursor.fetchall():
            d = dict(r)
            d["tot_debit"] = round(d["tot_debit"], 2)
            d["tot_credit"] = round(d["tot_credit"], 2)
            d["solde_global"] = round(d["reste_a_emarger"], 2)
            d["solde_non_lettre"] = round(d["solde_non_lettre"], 2)
            resultats.append(d)
        return resultats
    finally:
        conn.close()


def obtenir_details_tiers(id_tiers: str) -> dict | None:
    """Récupère la fiche complète d'un tiers par son code à 5 chiffres."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM tiers WHERE id_tiers = ?;", (id_tiers.strip(),))
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _generer_prochain_code_lettrage(cursor, id_tiers: str) -> str:
    """Génère le prochain code de lettrage alphabétique (AA, AB, ..., ZZ) pour un tiers donné."""
    cursor.execute(
        """
        SELECT DISTINCT UPPER(mt.code_lettrage) AS code
        FROM mouvements_tiers mt
        INNER JOIN mouvements m ON mt.id_mouvement = m.id_mouvement
        WHERE TRIM(m.id_compte) = ? AND mt.code_lettrage IS NOT NULL AND mt.code_lettrage != '';
        """,
        (id_tiers,),
    )
    codes_existants = {r["code"].strip() for r in cursor.fetchall()}

    for i in range(26):
        for j in range(26):
            candidat = f"{chr(65 + i)}{chr(65 + j)}"
            if candidat not in codes_existants:
                return candidat
    return f"L{len(codes_existants) + 1:03d}"


def obtenir_echeances_operation(id_op: int) -> dict[int, str]:
    """Retourne un dictionnaire {id_mouvement: date_echeance} pour les mouvements tiers d'une opération."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT m.id_mouvement, mt.date_echeance
            FROM mouvements m
            INNER JOIN mouvements_tiers mt ON mt.id_mouvement = m.id_mouvement
            WHERE m.id_op = ?
              AND mt.date_echeance IS NOT NULL
              AND TRIM(mt.date_echeance) != '';
            """,
            (int(id_op),),
        ).fetchall()
        return {int(r["id_mouvement"]): str(r["date_echeance"]).strip() for r in rows}
    finally:
        conn.close()


def definir_echeance_mouvement(
    id_mouvement: int, date_echeance: str | None
) -> tuple[bool, str]:
    """Enregistre ou modifie la date d'échéance (JJ/MM/AAAA) d'un mouvement de tiers."""
    date_propre = (date_echeance or "").strip()
    if date_propre:
        try:
            datetime.strptime(date_propre, "%d/%m/%Y")
        except ValueError:
            return (
                False,
                f"Date d'échéance invalide ({date_propre}). Format JJ/MM/AAAA requis.",
            )

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT o.annee, TRIM(m.id_compte) AS id_compte
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            WHERE m.id_mouvement = ?;
            """,
            (id_mouvement,),
        )
        row = cursor.fetchone()
        if not row:
            return False, f"Mouvement N°{id_mouvement} introuvable."

        if exercice_est_cloture(row["annee"]):
            return False, f"REFUS : L'exercice {row['annee']} est clôturé."

        cursor.execute("SELECT 1 FROM tiers WHERE id_tiers = ?;", (row["id_compte"],))
        if not cursor.fetchone():
            return False, f"Le compte {row['id_compte']} n'est pas rattaché à un tiers."

        cursor.execute(
            """
            INSERT INTO mouvements_tiers (id_mouvement, date_echeance)
            VALUES (?, ?)
            ON CONFLICT(id_mouvement) DO UPDATE SET date_echeance = excluded.date_echeance;
            """,
            (id_mouvement, date_propre if date_propre else None),
        )
        conn.commit()
        return True, "Date d'échéance mise à jour."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL échéance : {str(e)}"
    finally:
        conn.close()


# === FIN MORCEAU 2/4 : SOLDES TIERS, DÉTAILS & ÉCHÉANCES ===


# === DÉBUT MORCEAU 3/4 : MOUVEMENTS TIERS & LETTRAGE COMPLET / PARTIEL ===
def lister_mouvements_tiers(
    id_tiers: str,
    annee: int | None = None,
    uniquement_non_lettres: bool = False,
) -> list[dict]:
    """Liste les écritures d'un tiers sur l'exercice actif ainsi que les écritures non soldées des exercices antérieurs."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    code = id_tiers.strip()
    aujourdhui = session.obtenir_date_du_jour()

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT
                m.id_mouvement,
                o.id_op,
                o.annee,
                o.num_piece,
                o.date_op,
                o.libelle AS libelle_op,
                m.debit,
                m.credit,
                mt.date_echeance,
                mt.code_lettrage,
                mt.date_lettrage,
                COALESCE((
                    SELECT SUM(lp.montant_impute)
                    FROM lettrages_partiels lp
                    WHERE lp.id_mouvement = m.id_mouvement
                ), 0.0) AS montant_lettre
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN mouvements_tiers mt ON m.id_mouvement = mt.id_mouvement
            WHERE TRIM(m.id_compte) = ? AND o.annee <= ?
            ORDER BY o.annee ASC, o.num_piece ASC, m.id_mouvement ASC;
            """,
            (code, ex_cible),
        )
        lignes = []
        for r in cursor.fetchall():
            d = dict(r)
            d["debit"] = round(d["debit"], 2)
            d["credit"] = round(d["credit"], 2)
            montant_initial = d["debit"] if d["debit"] > 0 else d["credit"]
            d["montant_lettre"] = round(d["montant_lettre"], 2)

            code_l = d["code_lettrage"] or ""
            if code_l and code_l == code_l.upper() and d["montant_lettre"] == 0.0:
                d["montant_lettre"] = montant_initial

            reste = round(max(0.0, montant_initial - d["montant_lettre"]), 2)
            d["reste_a_lettrer"] = reste
            d["est_partiel"] = bool(code_l) and reste > 0.0

            # Masquer les écritures des exercices antérieurs déjà intégralement soldées
            if d["annee"] < ex_cible and reste <= 0.004 and bool(code_l):
                continue

            if uniquement_non_lettres and reste <= 0.004 and bool(code_l):
                continue

            en_retard = False
            if reste > 0.0 and d["date_echeance"]:
                try:
                    dt_ech = datetime.strptime(d["date_echeance"], "%d/%m/%Y").date()
                    en_retard = dt_ech < aujourdhui
                except ValueError:
                    en_retard = False
            d["est_en_retard"] = en_retard
            lignes.append(d)
        return lignes
    finally:
        conn.close()


def lettrer_mouvements_manuellement(
    id_tiers: str,
    ids_mouvements: list[int],
    annee: int | None = None,
) -> tuple[bool, str]:
    """Effectue un lettrage complet (AA) ou partiel (aa) y compris entre une créance antérieure et un règlement de l'exercice actif."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    if exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé."

    code_tiers = id_tiers.strip()
    ids_uniques = sorted({int(mid) for mid in ids_mouvements})
    if len(ids_uniques) < 2:
        return False, "Sélectionnez au moins 2 mouvements pour effectuer un lettrage."

    conn = get_connection()
    cursor = conn.cursor()
    try:
        placeholders = ",".join("?" for _ in ids_uniques)
        cursor.execute(
            f"""
            SELECT
                m.id_mouvement,
                TRIM(m.id_compte) AS id_compte,
                m.debit,
                m.credit,
                o.annee,
                mt.code_lettrage,
                COALESCE((
                    SELECT SUM(lp.montant_impute)
                    FROM lettrages_partiels lp
                    WHERE lp.id_mouvement = m.id_mouvement
                ), 0.0) AS deja_impute
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN mouvements_tiers mt ON m.id_mouvement = mt.id_mouvement
            WHERE m.id_mouvement IN ({placeholders});
            """,
            ids_uniques,
        )
        rows = cursor.fetchall()
        if len(rows) != len(ids_uniques):
            return False, "Un ou plusieurs mouvements sélectionnés sont introuvables."

        debits_dispo = []
        credits_dispo = []
        codes_partiels_existants = set()

        for r in rows:
            if r["id_compte"] != code_tiers:
                return False, "Tous les mouvements doivent appartenir au même tiers."
            if r["annee"] > ex_cible:
                return (
                    False,
                    f"Impossible de lettrer un mouvement d'un exercice futur ({r['annee']}).",
                )

            code_existant = (r["code_lettrage"] or "").strip()
            montant_init = round(r["debit"] if r["debit"] > 0 else r["credit"], 2)
            deja_imp = round(r["deja_impute"], 2)
            if (
                code_existant
                and code_existant == code_existant.upper()
                and deja_imp == 0.0
            ):
                deja_imp = montant_init

            reste = round(montant_init - deja_imp, 2)
            if reste <= 0.004:
                return (
                    False,
                    f"Le mouvement N°{r['id_mouvement']} est déjà intégralement lettré ({code_existant}).",
                )

            if code_existant:
                codes_partiels_existants.add(code_existant.upper())

            if r["debit"] > 0:
                debits_dispo.append({"id_mouvement": r["id_mouvement"], "reste": reste})
            elif r["credit"] > 0:
                credits_dispo.append(
                    {"id_mouvement": r["id_mouvement"], "reste": reste}
                )

        if len(codes_partiels_existants) > 1:
            return (
                False,
                "Impossible de mélanger plusieurs lots de lettrage partiel différents.",
            )

        tot_deb = round(sum(d["reste"] for d in debits_dispo), 2)
        tot_cred = round(sum(c["reste"] for c in credits_dispo), 2)

        if tot_deb <= 0.0 or tot_cred <= 0.0:
            return (
                False,
                "Sélectionnez au moins un mouvement au débit et un au crédit avec un reste > 0.",
            )

        montant_a_lettrer = round(min(tot_deb, tot_cred), 2)
        code_base = (
            next(iter(codes_partiels_existants))
            if codes_partiels_existants
            else _generer_prochain_code_lettrage(cursor, code_tiers)
        )
        date_jour = datetime.now().strftime("%d/%m/%Y")

        for groupe in (debits_dispo, credits_dispo):
            restant_a_repartir = montant_a_lettrer
            for item in groupe:
                if restant_a_repartir <= 0.004:
                    break
                part = round(min(item["reste"], restant_a_repartir), 2)
                restant_a_repartir = round(restant_a_repartir - part, 2)
                cursor.execute(
                    """
                    INSERT INTO lettrages_partiels (id_mouvement, code_lettrage, montant_impute, date_imputation)
                    VALUES (?, ?, ?, ?);
                    """,
                    (item["id_mouvement"], code_base, part, date_jour),
                )

        cursor.execute(
            """
            SELECT DISTINCT id_mouvement
            FROM lettrages_partiels
            WHERE UPPER(code_lettrage) = ?;
            """,
            (code_base,),
        )
        mids_lot = [row["id_mouvement"] for row in cursor.fetchall()]

        lot_est_complet = True
        for mid in mids_lot:
            cursor.execute(
                """
                SELECT
                    m.debit,
                    m.credit,
                    COALESCE((SELECT SUM(lp.montant_impute) FROM lettrages_partiels lp WHERE lp.id_mouvement = m.id_mouvement), 0.0) AS imp
                FROM mouvements m
                WHERE m.id_mouvement = ?;
                """,
                (mid,),
            )
            rm = cursor.fetchone()
            m_init = round(rm["debit"] if rm["debit"] > 0 else rm["credit"], 2)
            if round(m_init - rm["imp"], 2) > 0.004:
                lot_est_complet = False

        code_final = code_base.upper() if lot_est_complet else code_base.lower()

        for mid in mids_lot:
            cursor.execute(
                """
                INSERT INTO mouvements_tiers (id_mouvement, code_lettrage, date_lettrage)
                VALUES (?, ?, ?)
                ON CONFLICT(id_mouvement) DO UPDATE SET
                    code_lettrage = excluded.code_lettrage,
                    date_lettrage = excluded.date_lettrage;
                """,
                (mid, code_final, date_jour),
            )

        conn.commit()
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        type_let = "complet" if lot_est_complet else "partiel"
        enregistrer_audit(
            "TIERS",
            "LETTRAGE",
            f"Lettrage {type_let} '{code_final}' sur tiers {id_tiers} ({len(ids_uniques)} mvt(s))",
            annee=ex_cible,
        )
        if lot_est_complet:
            return (
                True,
                f"Lettrage complet '{code_final}' validé ({montant_a_lettrer:.2f} EUR soldés).",
            )
        return (
            True,
            f"Émargement partiel '{code_final}' enregistré pour {montant_a_lettrer:.2f} EUR.",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL lors du lettrage : {str(e)}"
    finally:
        conn.close()


def _trouver_combinaison_exacte(
    lignes_candidates: list[dict],
    cible_centimes: int,
    max_elements: int = 8,
    max_explorations: int = 15000,
) -> list[dict] | None:
    """Cherche une combinaison de lignes (2 à max_elements) dont la somme égale cible_centimes."""
    valides = [
        l
        for l in lignes_candidates
        if 0 < int(round(l["reste_a_lettrer"] * 100)) < cible_centimes
    ]
    if len(valides) < 2:
        return None

    explorations = 0
    n = len(valides)

    def backtrack(
        index_depart: int, reste: int, k_restant: int, chemin: list[dict]
    ) -> list[dict] | None:
        nonlocal explorations
        if reste == 0 and len(chemin) >= 2:
            return list(chemin)
        if k_restant == 0 or reste < 0 or index_depart >= n:
            return None

        for i in range(index_depart, n):
            explorations += 1
            if explorations > max_explorations:
                return None

            val = int(round(valides[i]["reste_a_lettrer"] * 100))
            if val > reste:
                continue

            chemin.append(valides[i])
            res = backtrack(i + 1, reste - val, k_restant - 1, chemin)
            if res is not None:
                return res
            chemin.pop()
        return None

    for taille in range(2, min(max_elements, n) + 1):
        resultat = backtrack(0, cible_centimes, taille, [])
        if resultat is not None:
            return resultat
        if explorations > max_explorations:
            break
    return None


def simuler_lettrage_masse(
    id_tiers: str,
    annee: int | None = None,
    avec_regroupement: bool = True,
    max_regroupement: int = 8,
) -> list[dict]:
    """
    Calcule les lots de lettrage possibles sans toucher à la base de données.
    Retourne une liste de lots détaillés prêts à être affichés dans un aperçu.
    """
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    mouvements = lister_mouvements_tiers(
        id_tiers, annee=ex_cible, uniquement_non_lettres=True
    )
    debits = [m for m in mouvements if m["debit"] > 0 and not m["code_lettrage"]]
    credits = [m for m in mouvements if m["credit"] > 0 and not m["code_lettrage"]]

    if not debits or not credits:
        return []

    debits_utilises: set[int] = set()
    credits_utilises: set[int] = set()
    lots_simules: list[dict] = []

    def ajouter_lot(
        type_lot: str, lignes_deb: list[dict], lignes_cred: list[dict]
    ) -> None:
        toutes_lignes = lignes_deb + lignes_cred
        montant_total = round(sum(l["reste_a_lettrer"] for l in lignes_deb), 2)
        lots_simules.append(
            {
                "type": type_lot,
                "montant": montant_total,
                "ids_mouvements": [l["id_mouvement"] for l in toutes_lignes],
                "lignes": toutes_lignes,
            }
        )

    # --- PASSE 1 : Paires exactes 1 pour 1 (FIFO) ---
    for deb in debits:
        if deb["id_mouvement"] in debits_utilises:
            continue
        m_deb = int(round(deb["reste_a_lettrer"] * 100))
        for cred in credits:
            if cred["id_mouvement"] in credits_utilises:
                continue
            m_cred = int(round(cred["reste_a_lettrer"] * 100))
            if m_deb == m_cred:
                ajouter_lot("Paire 1-1", [deb], [cred])
                debits_utilises.add(deb["id_mouvement"])
                credits_utilises.add(cred["id_mouvement"])
                break

    # --- PASSE 2 & 3 : Regroupements multiples ---
    if avec_regroupement:
        # Passe 2 : 1 Crédit = Somme de N Débits
        for cred in credits:
            if cred["id_mouvement"] in credits_utilises:
                continue
            cible = int(round(cred["reste_a_lettrer"] * 100))
            dispos_deb = [d for d in debits if d["id_mouvement"] not in debits_utilises]

            debs_trouves = _trouver_combinaison_exacte(
                dispos_deb, cible, max_elements=max_regroupement
            )
            if debs_trouves:
                ajouter_lot(f"Groupe {len(debs_trouves)}D-1C", debs_trouves, [cred])
                credits_utilises.add(cred["id_mouvement"])
                debits_utilises.update(d["id_mouvement"] for d in debs_trouves)

        # Passe 3 : 1 Débit = Somme de N Crédits
        for deb in debits:
            if deb["id_mouvement"] in debits_utilises:
                continue
            cible = int(round(deb["reste_a_lettrer"] * 100))
            dispos_cred = [
                c for c in credits if c["id_mouvement"] not in credits_utilises
            ]

            creds_trouves = _trouver_combinaison_exacte(
                dispos_cred, cible, max_elements=max_regroupement
            )
            if creds_trouves:
                ajouter_lot(f"Groupe 1D-{len(creds_trouves)}C", [deb], creds_trouves)
                debits_utilises.add(deb["id_mouvement"])
                credits_utilises.update(c["id_mouvement"] for c in creds_trouves)

    return lots_simules


def appliquer_lots_simules(
    id_tiers: str,
    lots_selectionnes: list[dict],
    annee: int | None = None,
) -> tuple[bool, str]:
    """Enregistre en base uniquement les lots validés par l'utilisateur."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    if exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé."

    if not lots_selectionnes:
        return False, "Aucun lot sélectionné pour le lettrage."

    nb_lots = 0
    nb_ecritures = 0
    for lot in lots_selectionnes:
        ids = lot["ids_mouvements"]
        succes, _ = lettrer_mouvements_manuellement(
            id_tiers=id_tiers,
            ids_mouvements=ids,
            annee=ex_cible,
        )
        if succes:
            nb_lots += 1
            nb_ecritures += len(ids)

    return (
        True,
        f"Lettrage validé : {nb_lots} lot(s) enregistré(s) ({nb_ecritures} écritures soldées).",
    )


def lettrer_automatiquement_masse(
    id_tiers: str,
    annee: int | None = None,
    avec_regroupement: bool = True,
    max_regroupement: int = 8,
) -> tuple[bool, str]:
    """Lettre automatiquement sans aperçu préalable en réutilisant la simulation."""
    lots = simuler_lettrage_masse(
        id_tiers=id_tiers,
        annee=annee,
        avec_regroupement=avec_regroupement,
        max_regroupement=max_regroupement,
    )
    if not lots:
        return False, "Aucune correspondance exacte ou groupée trouvée."
    return appliquer_lots_simules(
        id_tiers=id_tiers, lots_selectionnes=lots, annee=annee
    )


# === FIN MORCEAU 3/4 : MOUVEMENTS TIERS & LETTRAGE COMPLET / PARTIEL ===


# === DÉBUT MORCEAU 4/4 : DÉLETTRAGE & ÉCHÉANCIER GLOBAL ===
def delettrer_code(
    id_tiers: str, code_lettrage: str, annee: int | None = None
) -> tuple[bool, str]:
    """Supprime un code de lettrage (complet ou partiel) et ses ventilations associées."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    if exercice_est_cloture(ex_cible):
        return False, f"REFUS : L'exercice {ex_cible} est clôturé."

    code_t = id_tiers.strip()
    code_l = code_lettrage.strip().upper()
    if not code_l:
        return False, "Code de lettrage vide."

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT mt.id_mouvement
            FROM mouvements_tiers mt
            INNER JOIN mouvements m ON mt.id_mouvement = m.id_mouvement
            INNER JOIN operations o ON m.id_op = o.id_op
            WHERE TRIM(m.id_compte) = ? AND o.annee <= ? AND UPPER(mt.code_lettrage) = ?;
            """,
            (code_t, ex_cible, code_l),
        )
        ids = [r["id_mouvement"] for r in cursor.fetchall()]
        if not ids:
            return False, f"Aucune écriture lettrée '{code_l}' trouvée pour {code_t}."

        placeholders = ",".join("?" for _ in ids)
        cursor.execute(
            f"""
            DELETE FROM lettrages_partiels
            WHERE id_mouvement IN ({placeholders}) AND UPPER(code_lettrage) = ?;
            """,
            [*ids, code_l],
        )
        cursor.execute(
            f"""
            UPDATE mouvements_tiers
            SET code_lettrage = NULL, date_lettrage = NULL
            WHERE id_mouvement IN ({placeholders});
            """,
            ids,
        )
        conn.commit()
        return (
            True,
            f"Lettrage '{code_l}' annulé ({len(ids)} écriture(s) délettrée(s)).",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL lors du délettrage : {str(e)}"
    finally:
        conn.close()


def lister_echeancier_global(annee: int | None = None) -> list[dict]:
    """Retourne les créances et dettes ayant un reste à régler non nul (exercice actif et antérieurs)."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    aujourdhui = session.obtenir_date_du_jour()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT
                t.id_tiers,
                t.type_tiers,
                t.nom,
                m.id_mouvement,
                o.annee,
                o.num_piece,
                o.date_op,
                o.libelle AS libelle_op,
                m.debit,
                m.credit,
                mt.date_echeance,
                mt.code_lettrage,
                COALESCE((
                    SELECT SUM(lp.montant_impute)
                    FROM lettrages_partiels lp
                    WHERE lp.id_mouvement = m.id_mouvement
                ), 0.0) AS montant_lettre
            FROM mouvements m
            INNER JOIN operations o ON m.id_op = o.id_op
            INNER JOIN tiers t ON TRIM(m.id_compte) = t.id_tiers
            LEFT JOIN mouvements_tiers mt ON m.id_mouvement = mt.id_mouvement
            WHERE o.annee <= ?
            ORDER BY
                CASE WHEN mt.date_echeance IS NULL OR mt.date_echeance = '' THEN 1 ELSE 0 END,
                substr(mt.date_echeance, 7, 4) || substr(mt.date_echeance, 4, 2) || substr(mt.date_echeance, 1, 2) ASC,
                o.annee ASC,
                o.num_piece ASC;
            """,
            (ex_cible,),
        )
        echeances = []
        for r in cursor.fetchall():
            d = dict(r)
            deb_init = round(d["debit"], 2)
            cred_init = round(d["credit"], 2)
            code_l = d["code_lettrage"] or ""
            imp = round(d["montant_lettre"], 2)

            if code_l and code_l == code_l.upper() and imp == 0.0:
                imp = deb_init if deb_init > 0 else cred_init

            d["debit"] = round(max(0.0, deb_init - imp), 2) if deb_init > 0 else 0.0
            d["credit"] = round(max(0.0, cred_init - imp), 2) if cred_init > 0 else 0.0

            if d["debit"] <= 0.004 and d["credit"] <= 0.004:
                continue

            en_retard = False
            if d["date_echeance"]:
                try:
                    dt_ech = datetime.strptime(d["date_echeance"], "%d/%m/%Y").date()
                    en_retard = dt_ech < aujourdhui
                except ValueError:
                    en_retard = False
            d["est_en_retard"] = en_retard
            echeances.append(d)
        return echeances
    finally:
        conn.close()


# === FIN MORCEAU 4/4 : DÉLETTRAGE & ÉCHÉANCIER GLOBAL ===
