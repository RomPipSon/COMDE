# ==============================================================================
# FICHIER : modules/tiers/tiers_suivi_data.py
# RÔLE    : Logique métier du suivi élargi des tiers / partenaires sur les
#           mouvements des classes 4, 6 et 7 (référentiel, suggestions par
#           compte, liaison mouvements, synthèse Decimal & maintenance).
# ==============================================================================
from datetime import datetime
from decimal import Decimal
import re
import unicodedata

import core.session as session
from core.bdd import exercice_est_cloture, get_connection
from utils.filtre_moteur import distance_levenshtein
from utils.montants import ZERO_DECIMAL, arrondir_montant, vers_decimal

CLASSES_TIERS_SUIVI = ("4", "6", "7")
NOM_TIERS_DIVERS = "Divers"


def normaliser_nom_tiers(nom: str | None) -> str:
    """Normalise un nom de tiers (sans accents, minuscules, ponctuation -> espace)."""
    texte = str(nom or "").strip()
    if not texte:
        return ""
    sans_accents = "".join(
        c for c in unicodedata.normalize("NFKD", texte) if not unicodedata.combining(c)
    )
    propre = re.sub(r"[.\-_'/]+", " ", sans_accents.lower())
    return " ".join(propre.split())


def cle_canonique_tiers(nom: str | None) -> str:
    """Clé alphanumérique compacte sans accents ni ponctuation (ex. 'E.D.F.' -> 'edf')."""
    norm = normaliser_nom_tiers(nom)
    return re.sub(r"[^a-z0-9]", "", norm)


def calculer_similarite_tiers(nom_a: str, nom_b: str) -> tuple[float, str]:
    """
    Évalue la proximité entre deux noms de tiers.
    Retourne (score [0..1], motif) ou (0.0, '') s'ils ne sont pas considérés proches.
    """
    ca = cle_canonique_tiers(nom_a)
    cb = cle_canonique_tiers(nom_b)
    if not ca or not cb:
        return 0.0, ""
    if ca == cb:
        return 1.0, "Équivalent exact"

    dist = distance_levenshtein(ca, cb)
    max_len = max(len(ca), len(cb))
    min_len = min(len(ca), len(cb))
    ratio = 1.0 - (dist / max_len) if max_len > 0 else 0.0

    if ratio >= 0.72 or (min_len >= 4 and dist <= 1):
        pct = int(round(ratio * 100))
        return round(ratio, 2), f"Similaire à {pct} %"

    if min_len >= 4 and (ca in cb or cb in ca):
        return 0.75, "Nom inclus"

    return 0.0, ""


def detecter_tiers_similaires(
    nom: str,
    exclure_id: int | None = None,
    inclure_inactifs: bool = True,
) -> list[dict]:
    """Détecte les tiers existants proches d'un nom saisi (triés par score décroissant)."""
    if not cle_canonique_tiers(nom):
        return []

    conn = get_connection()
    cursor = conn.cursor()
    try:
        where_act = "" if inclure_inactifs else "AND actif = 1"
        cursor.execute(
            f"""
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE est_divers = 0 {where_act};
            """
        )
        candidats = []
        for r in cursor.fetchall():
            pid = int(r["id_partenaire"])
            if exclure_id is not None and pid == int(exclure_id):
                continue
            score, motif = calculer_similarite_tiers(nom, str(r["nom"]))
            if score > 0.0:
                candidats.append(
                    {
                        "id_partenaire": pid,
                        "nom": str(r["nom"]),
                        "id_tiers_cl4": r["id_tiers_cl4"],
                        "actif": int(r["actif"]),
                        "score": score,
                        "motif": motif,
                    }
                )
        candidats.sort(key=lambda x: (-x["score"], -x["actif"], x["nom"].lower()))
        return candidats
    finally:
        conn.close()


def lister_doublons_potentiels() -> list[dict]:
    """Scanne les tiers actifs pour repérer les paires suspectes (source = moins utilisé, cible = plus utilisé)."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT
                r.id_partenaire,
                r.nom,
                COUNT(mp.id_mouvement) AS nb_mvts
            FROM repertoire_tiers r
            LEFT JOIN mouvements_partenaires mp ON r.id_partenaire = mp.id_partenaire
            WHERE r.actif = 1 AND r.est_divers = 0
            GROUP BY r.id_partenaire, r.nom
            ORDER BY r.nom COLLATE NOCASE ASC;
            """
        )
        tiers_list = [dict(r) for r in cursor.fetchall()]

        paires = []
        n = len(tiers_list)
        for i in range(n):
            a = tiers_list[i]
            for j in range(i + 1, n):
                b = tiers_list[j]
                score, motif = calculer_similarite_tiers(a["nom"], b["nom"])
                if score > 0.0:
                    # Par défaut : on fusionne le moins utilisé (source) vers le plus utilisé (cible)
                    if int(a["nb_mvts"]) >= int(b["nb_mvts"]):
                        cible, source = a, b
                    else:
                        cible, source = b, a
                    paires.append(
                        {
                            "source": {
                                "id_partenaire": int(source["id_partenaire"]),
                                "nom": str(source["nom"]),
                                "nb_mvts": int(source["nb_mvts"]),
                            },
                            "cible": {
                                "id_partenaire": int(cible["id_partenaire"]),
                                "nom": str(cible["nom"]),
                                "nb_mvts": int(cible["nb_mvts"]),
                            },
                            "score": score,
                            "motif": motif,
                        }
                    )
        paires.sort(key=lambda x: (-x["score"], x["cible"]["nom"].lower()))
        return paires
    finally:
        conn.close()


def _date_fr_vers_iso(date_fr: str | None) -> str | None:
    """Convertit une date JJ/MM/AAAA en AAAA-MM-JJ pour comparaisons SQL."""
    if not date_fr:
        return None
    texte = str(date_fr).strip()
    if not texte:
        return None
    try:
        return datetime.strptime(texte, "%d/%m/%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def compte_eligible_suivi_tiers(id_compte: str | None) -> bool:
    """Retourne True si le compte (5 chiffres) relève des classes 4, 6 ou 7."""
    cpt = str(id_compte or "").strip()
    return len(cpt) == 5 and cpt.isdigit() and cpt[0] in CLASSES_TIERS_SUIVI


def obtenir_ou_creer_tiers_divers(conn=None) -> dict:
    """Retourne le tiers système « Divers » (le crée s'il est absent)."""
    doit_fermer = conn is None
    if conn is None:
        conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE est_divers = 1
            LIMIT 1;
            """
        )
        row = cursor.fetchone()
        if row is not None:
            return dict(row)

        cursor.execute(
            """
            INSERT OR IGNORE INTO repertoire_tiers (nom, id_tiers_cl4, est_divers, actif)
            VALUES (?, NULL, 1, 1);
            """,
            (NOM_TIERS_DIVERS,),
        )
        cursor.execute(
            """
            UPDATE repertoire_tiers
            SET est_divers = 1, actif = 1
            WHERE nom = ? COLLATE NOCASE;
            """,
            (NOM_TIERS_DIVERS,),
        )
        if doit_fermer:
            conn.commit()
        cursor.execute(
            """
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE est_divers = 1
            LIMIT 1;
            """
        )
        return dict(cursor.fetchone())
    finally:
        if doit_fermer:
            conn.close()


def obtenir_partenaire(id_partenaire: int) -> dict | None:
    """Retourne un partenaire du référentiel par son identifiant."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE id_partenaire = ?;
            """,
            (int(id_partenaire),),
        )
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def lister_tous_partenaires(inclure_inactifs: bool = False) -> list[dict]:
    """Liste les partenaires du référentiel (actifs par défaut, Divers en dernier)."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        obtenir_ou_creer_tiers_divers(conn)
        conn.commit()
        where = "" if inclure_inactifs else "WHERE actif = 1"
        cursor.execute(
            f"""
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            {where}
            ORDER BY est_divers ASC, nom COLLATE NOCASE ASC;
            """
        )
        return [dict(r) for r in cursor.fetchall()]
    finally:
        conn.close()


def creer_partenaire(
    nom: str, id_tiers_cl4: str | None = None
) -> tuple[bool, str, dict | None]:
    """Crée un partenaire (ou réactive s'il existait en sommeil)."""
    nom_propre = " ".join(str(nom or "").split())
    if not nom_propre:
        return False, "Le nom du tiers est obligatoire.", None

    code_cl4 = str(id_tiers_cl4).strip() if id_tiers_cl4 else None
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE nom = ? COLLATE NOCASE;
            """,
            (nom_propre,),
        )
        existant = cursor.fetchone()
        if existant is None:
            cle_cible = cle_canonique_tiers(nom_propre)
            if cle_cible:
                cursor.execute(
                    """
                    SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
                    FROM repertoire_tiers;
                    """
                )
                for r_ex in cursor.fetchall():
                    if cle_canonique_tiers(r_ex["nom"]) == cle_cible:
                        existant = r_ex
                        break

        if existant is not None:
            ex_dict = dict(existant)
            if ex_dict["actif"] == 0:
                cursor.execute(
                    "UPDATE repertoire_tiers SET actif = 1 WHERE id_partenaire = ?;",
                    (ex_dict["id_partenaire"],),
                )
                conn.commit()
                ex_dict["actif"] = 1
                return True, f"Tiers « {ex_dict['nom']} » réactivé.", ex_dict
            return (
                False,
                f"Le tiers « {ex_dict['nom']} » existe déjà.",
                ex_dict,
            )

        cursor.execute(
            """
            INSERT INTO repertoire_tiers (nom, id_tiers_cl4, est_divers, actif)
            VALUES (?, ?, 0, 1);
            """,
            (nom_propre, code_cl4),
        )
        new_id = cursor.lastrowid
        conn.commit()
        partenaire = {
            "id_partenaire": new_id,
            "nom": nom_propre,
            "id_tiers_cl4": code_cl4,
            "est_divers": 0,
            "actif": 1,
        }
        return True, f"Tiers « {nom_propre} » créé avec succès.", partenaire
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL lors de la création du tiers : {e}", None
    finally:
        conn.close()


def synchroniser_partenaire_depuis_tiers_cl4(id_compte: str) -> dict | None:
    """Si id_compte (4xxxx) existe dans la table tiers, garantit son entrée liée dans repertoire_tiers."""
    cpt = str(id_compte or "").strip()
    if len(cpt) != 5 or not cpt.startswith("4"):
        return None

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT id_tiers, nom FROM tiers WHERE id_tiers = ?;",
            (cpt,),
        )
        row_t = cursor.fetchone()
        if row_t is None:
            return None

        cursor.execute(
            """
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE id_tiers_cl4 = ?;
            """,
            (cpt,),
        )
        row_p = cursor.fetchone()
        if row_p is not None:
            if row_p["actif"] == 0:
                cursor.execute(
                    "UPDATE repertoire_tiers SET actif = 1 WHERE id_partenaire = ?;",
                    (row_p["id_partenaire"],),
                )
                conn.commit()
            res = dict(row_p)
            res["actif"] = 1
            return res

        nom_tiers = " ".join(str(row_t["nom"] or "").split()) or f"Tiers {cpt}"
        # Vérifier si un partenaire libre porte déjà exactement ce nom (sans lien cl. 4)
        cursor.execute(
            """
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE nom = ? COLLATE NOCASE;
            """,
            (nom_tiers,),
        )
        row_homonyme = cursor.fetchone()
        if row_homonyme is not None and row_homonyme["id_tiers_cl4"] is None and row_homonyme["est_divers"] == 0:
            cursor.execute(
                """
                UPDATE repertoire_tiers
                SET id_tiers_cl4 = ?, actif = 1
                WHERE id_partenaire = ?;
                """,
                (cpt, row_homonyme["id_partenaire"]),
            )
            conn.commit()
            res = dict(row_homonyme)
            res["id_tiers_cl4"] = cpt
            res["actif"] = 1
            return res

        nom_final = nom_tiers if row_homonyme is None else f"{nom_tiers} ({cpt})"
        cursor.execute(
            """
            INSERT INTO repertoire_tiers (nom, id_tiers_cl4, est_divers, actif)
            VALUES (?, ?, 0, 1);
            """,
            (nom_final, cpt),
        )
        new_id = cursor.lastrowid
        conn.commit()
        return {
            "id_partenaire": new_id,
            "nom": nom_final,
            "id_tiers_cl4": cpt,
            "est_divers": 0,
            "actif": 1,
        }
    except Exception:
        conn.rollback()
        return None
    finally:
        conn.close()


def lister_suggestions_tiers_pour_compte(id_compte: str) -> dict:
    """
    Construit les suggestions intelligentes de tiers pour un compte donné
    (uniquement parmi les tiers renseignés par l'utilisateur + Divers) :
      - tiers_cl4_preselectionne : None (pas d'auto-import des intitulés de comptes cl. 4)
      - utilises_compte : tiers déjà utilisés sur ce compte (triés par nb_utilisations DESC, nom ASC)
      - autres_tiers : autres tiers actifs (hors Divers et hors utilises_compte), triés A-Z
      - tiers_divers : le tiers système « Divers »
    """
    cpt = str(id_compte or "").strip()
    tiers_cl4 = None

    conn = get_connection()
    cursor = conn.cursor()
    try:
        tiers_divers = obtenir_ou_creer_tiers_divers(conn)
        conn.commit()

        cursor.execute(
            """
            SELECT
                r.id_partenaire,
                r.nom,
                r.id_tiers_cl4,
                r.est_divers,
                r.actif,
                COUNT(mp.id_mouvement) AS nb_utilisations
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN repertoire_tiers r ON mp.id_partenaire = r.id_partenaire
            WHERE m.id_compte = ?
              AND r.actif = 1
              AND r.est_divers = 0
            GROUP BY r.id_partenaire, r.nom, r.id_tiers_cl4, r.est_divers, r.actif
            ORDER BY nb_utilisations DESC, r.nom COLLATE NOCASE ASC;
            """,
            (cpt,),
        )
        utilises = [dict(r) for r in cursor.fetchall()]

        ids_utilises = {u["id_partenaire"] for u in utilises}

        # Si le compte 4xxxx a un tiers nominatif qui n'a pas encore été utilisé, on le place en tête des suggestions
        if tiers_cl4 and tiers_cl4["id_partenaire"] not in ids_utilises:
            entree_cl4 = dict(tiers_cl4)
            entree_cl4["nb_utilisations"] = 0
            utilises.insert(0, entree_cl4)
            ids_utilises.add(tiers_cl4["id_partenaire"])

        cursor.execute(
            """
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE actif = 1 AND est_divers = 0
            ORDER BY nom COLLATE NOCASE ASC;
            """
        )
        autres = []
        for r in cursor.fetchall():
            if r["id_partenaire"] not in ids_utilises:
                d = dict(r)
                d["nb_utilisations"] = 0
                autres.append(d)

        return {
            "tiers_cl4_preselectionne": tiers_cl4,
            "utilises_compte": utilises,
            "autres_tiers": autres,
            "tiers_divers": tiers_divers,
        }
    finally:
        conn.close()


def definir_partenaire_mouvement(
    id_mouvement: int, id_partenaire: int | None
) -> tuple[bool, str]:
    """Associe (ou dissocie si None) un partenaire à un mouvement comptable."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        if id_partenaire is None:
            cursor.execute(
                "DELETE FROM mouvements_partenaires WHERE id_mouvement = ?;",
                (int(id_mouvement),),
            )
            conn.commit()
            return True, "Tiers retiré du mouvement."

        cursor.execute(
            "SELECT 1 FROM repertoire_tiers WHERE id_partenaire = ?;",
            (int(id_partenaire),),
        )
        if cursor.fetchone() is None:
            return False, "Tiers introuvable dans le référentiel."

        cursor.execute(
            """
            INSERT INTO mouvements_partenaires (id_mouvement, id_partenaire)
            VALUES (?, ?)
            ON CONFLICT(id_mouvement) DO UPDATE SET id_partenaire = excluded.id_partenaire;
            """,
            (int(id_mouvement), int(id_partenaire)),
        )
        conn.commit()
        return True, "Tiers associé au mouvement."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL lors de l'affectation du tiers : {e}"
    finally:
        conn.close()


def reaffecter_partenaire_mouvement(
    id_mouvement: int, id_partenaire: int | None
) -> tuple[bool, str]:
    """Modifie le tiers d'un mouvement existant (vérifie que l'exercice n'est pas clôturé)."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT o.annee, m.id_compte
            FROM mouvements m
            JOIN operations o ON m.id_op = o.id_op
            WHERE m.id_mouvement = ?;
            """,
            (int(id_mouvement),),
        )
        row = cursor.fetchone()
        if row is None:
            return False, "Mouvement introuvable."
        if exercice_est_cloture(int(row["annee"])):
            return False, f"Action refusée : l'exercice {row['annee']} est clôturé."
        if not compte_eligible_suivi_tiers(row["id_compte"]):
            return (
                False,
                f"Le compte {row['id_compte']} n'est pas éligible au suivi tiers (classes 4, 6 et 7 uniquement).",
            )
    finally:
        conn.close()

    return definir_partenaire_mouvement(id_mouvement, id_partenaire)


def obtenir_partenaires_operation(id_op: int) -> dict[int, dict]:
    """Retourne un dictionnaire {id_mouvement: {'id_partenaire': int, 'nom': str, 'est_divers': int}} pour une opération."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT mp.id_mouvement, r.id_partenaire, r.nom, r.est_divers
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN repertoire_tiers r ON mp.id_partenaire = r.id_partenaire
            WHERE m.id_op = ?;
            """,
            (int(id_op),),
        )
        return {
            int(r["id_mouvement"]): {
                "id_partenaire": int(r["id_partenaire"]),
                "nom": str(r["nom"]),
                "est_divers": int(r["est_divers"]),
            }
            for r in cursor.fetchall()
        }
    finally:
        conn.close()


def renommer_partenaire(id_partenaire: int, nouveau_nom: str) -> tuple[bool, str]:
    """Renomme un partenaire (interdit sur le tiers système Divers)."""
    nom_propre = " ".join(str(nouveau_nom or "").split())
    if not nom_propre:
        return False, "Le nouveau nom ne peut pas être vide."

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT nom, est_divers FROM repertoire_tiers WHERE id_partenaire = ?;",
            (int(id_partenaire),),
        )
        row = cursor.fetchone()
        if row is None:
            return False, "Tiers introuvable."
        if int(row["est_divers"]) == 1:
            return False, "Le tiers système « Divers » ne peut pas être renommé."

        cursor.execute(
            """
            SELECT id_partenaire FROM repertoire_tiers
            WHERE nom = ? COLLATE NOCASE AND id_partenaire != ?;
            """,
            (nom_propre, int(id_partenaire)),
        )
        if cursor.fetchone() is not None:
            return (
                False,
                f"Un autre tiers nommé « {nom_propre} » existe déjà (utilisez la fusion).",
            )

        cle_cible = cle_canonique_tiers(nom_propre)
        if cle_cible:
            cursor.execute(
                "SELECT id_partenaire, nom FROM repertoire_tiers WHERE id_partenaire != ?;",
                (int(id_partenaire),),
            )
            for r_ex in cursor.fetchall():
                if cle_canonique_tiers(r_ex["nom"]) == cle_cible:
                    return (
                        False,
                        f"Un tiers équivalent « {r_ex['nom']} » existe déjà (utilisez la fusion).",
                    )

        cursor.execute(
            "UPDATE repertoire_tiers SET nom = ? WHERE id_partenaire = ?;",
            (nom_propre, int(id_partenaire)),
        )
        conn.commit()
        return True, f"Tiers renommé en « {nom_propre} »."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL lors du renommage : {e}"
    finally:
        conn.close()


def fusionner_partenaires(id_source: int, id_cible: int) -> tuple[bool, str]:
    """Fusionne atomiquement id_source dans id_cible (mouvements + abonnements) puis supprime id_source."""
    if int(id_source) == int(id_cible):
        return False, "La source et la cible de fusion doivent être différentes."

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            "SELECT id_partenaire, nom, id_tiers_cl4, est_divers FROM repertoire_tiers WHERE id_partenaire = ?;",
            (int(id_source),),
        )
        src = cursor.fetchone()
        cursor.execute(
            "SELECT id_partenaire, nom, id_tiers_cl4, est_divers FROM repertoire_tiers WHERE id_partenaire = ?;",
            (int(id_cible),),
        )
        cib = cursor.fetchone()

        if src is None or cib is None:
            conn.rollback()
            return False, "Tiers source ou cible introuvable."
        if int(src["est_divers"]) == 1:
            conn.rollback()
            return False, "Le tiers système « Divers » ne peut pas être fusionné en tant que source."

        cursor.execute(
            "UPDATE mouvements_partenaires SET id_partenaire = ? WHERE id_partenaire = ?;",
            (int(id_cible), int(id_source)),
        )
        nb_mvts = cursor.rowcount

        cursor.execute(
            "UPDATE abonnements SET id_partenaire = ? WHERE id_partenaire = ?;",
            (int(id_cible), int(id_source)),
        )

        # Conserver le lien cl. 4 si la cible n'en a pas et que la source en avait un
        lien_cl4 = src["id_tiers_cl4"] if not cib["id_tiers_cl4"] else None
        cursor.execute(
            "DELETE FROM repertoire_tiers WHERE id_partenaire = ?;",
            (int(id_source),),
        )
        if lien_cl4:
            cursor.execute(
                "UPDATE repertoire_tiers SET id_tiers_cl4 = ? WHERE id_partenaire = ?;",
                (lien_cl4, int(id_cible)),
            )

        cursor.execute(
            "UPDATE repertoire_tiers SET actif = 1 WHERE id_partenaire = ?;",
            (int(id_cible),),
        )
        conn.commit()
        return (
            True,
            f"« {src['nom']} » fusionné dans « {cib['nom']} » ({nb_mvts} mouvement(s) transféré(s)).",
        )
    except Exception as e:
        conn.rollback()
        return False, f"Erreur lors de la fusion : {e}"
    finally:
        conn.close()


def archiver_ou_supprimer_partenaire(id_partenaire: int) -> tuple[bool, str]:
    """Supprime un partenaire s'il n'est utilisé nulle part, sinon le passe en sommeil (actif=0)."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT nom, est_divers, actif FROM repertoire_tiers WHERE id_partenaire = ?;",
            (int(id_partenaire),),
        )
        row = cursor.fetchone()
        if row is None:
            return False, "Tiers introuvable."
        if int(row["est_divers"]) == 1:
            return False, "Le tiers système « Divers » ne peut pas être supprimé ni archivé."

        cursor.execute(
            "SELECT COUNT(*) AS nb FROM mouvements_partenaires WHERE id_partenaire = ?;",
            (int(id_partenaire),),
        )
        nb_mvts = int(cursor.fetchone()["nb"])
        cursor.execute(
            "SELECT COUNT(*) AS nb FROM abonnements WHERE id_partenaire = ?;",
            (int(id_partenaire),),
        )
        nb_abo = int(cursor.fetchone()["nb"])

        if nb_mvts == 0 and nb_abo == 0:
            cursor.execute(
                "DELETE FROM repertoire_tiers WHERE id_partenaire = ?;",
                (int(id_partenaire),),
            )
            conn.commit()
            return True, f"Tiers « {row['nom']} » supprimé définitivement."

        nouveau_statut = 0 if int(row["actif"]) == 1 else 1
        cursor.execute(
            "UPDATE repertoire_tiers SET actif = ? WHERE id_partenaire = ?;",
            (nouveau_statut, int(id_partenaire)),
        )
        conn.commit()
        if nouveau_statut == 0:
            return (
                True,
                f"Tiers « {row['nom']} » utilisé ({nb_mvts} mvt, {nb_abo} abo) : mis en sommeil.",
            )
        return True, f"Tiers « {row['nom']} » réactivé."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL : {e}"
    finally:
        conn.close()


def lister_synthese_partenaires(
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    inclure_inactifs: bool = False,
) -> list[dict]:
    """
    Calcule la synthèse par partenaire sur l'exercice (et plage optionnelle) en Decimal :
      - total_charges  : classe 6 (débit - crédit)
      - total_produits : classe 7 (crédit - débit)
      - solde_cl4      : classe 4 (débit - crédit)
      - nb_mouvements, nb_operations
    """
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    iso_deb = _date_fr_vers_iso(date_debut)
    iso_fin = _date_fr_vers_iso(date_fin)

    conn = get_connection()
    cursor = conn.cursor()
    try:
        obtenir_ou_creer_tiers_divers(conn)
        conn.commit()

        where_act = "" if inclure_inactifs else "WHERE actif = 1"
        cursor.execute(
            f"""
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            {where_act}
            ORDER BY est_divers ASC, nom COLLATE NOCASE ASC;
            """
        )
        partenaires = {
            int(r["id_partenaire"]): {
                "id_partenaire": int(r["id_partenaire"]),
                "nom": str(r["nom"]),
                "id_tiers_cl4": r["id_tiers_cl4"],
                "est_divers": int(r["est_divers"]),
                "actif": int(r["actif"]),
                "nb_mouvements": 0,
                "_ops": set(),
                "_comptes": set(),
                "_charges": ZERO_DECIMAL,
                "_produits": ZERO_DECIMAL,
                "_solde_cl4": ZERO_DECIMAL,
            }
            for r in cursor.fetchall()
        }

        # Collecte de tous les comptes utilisés historiquement par chaque partenaire
        cursor.execute(
            """
            SELECT DISTINCT mp.id_partenaire, m.id_compte
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement;
            """
        )
        for rc in cursor.fetchall():
            pid_c = int(rc["id_partenaire"])
            if pid_c in partenaires and rc["id_compte"]:
                partenaires[pid_c]["_comptes"].add(str(rc["id_compte"]).strip())

        clauses = ["o.annee = ?"]
        params: list = [ex_cible]
        expr_iso = "substr(o.date_op, 7, 4) || '-' || substr(o.date_op, 4, 2) || '-' || substr(o.date_op, 1, 2)"
        if iso_deb:
            clauses.append(f"{expr_iso} >= ?")
            params.append(iso_deb)
        if iso_fin:
            clauses.append(f"{expr_iso} <= ?")
            params.append(iso_fin)

        cursor.execute(
            f"""
            SELECT
                mp.id_partenaire,
                m.id_op,
                m.id_compte,
                m.debit,
                m.credit
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN operations o ON m.id_op = o.id_op
            WHERE {' AND '.join(clauses)};
            """,
            params,
        )

        for r in cursor.fetchall():
            pid = int(r["id_partenaire"])
            if pid not in partenaires:
                continue
            p = partenaires[pid]
            p["nb_mouvements"] += 1
            p["_ops"].add(int(r["id_op"]))

            cpt = str(r["id_compte"] or "").strip()
            deb = vers_decimal(r["debit"])
            cred = vers_decimal(r["credit"])

            if cpt.startswith("6"):
                p["_charges"] += deb - cred
            elif cpt.startswith("7"):
                p["_produits"] += cred - deb
            elif cpt.startswith("4"):
                p["_solde_cl4"] += deb - cred

        resultats = []
        for p in partenaires.values():
            resultats.append(
                {
                    "id_partenaire": p["id_partenaire"],
                    "nom": p["nom"],
                    "id_tiers_cl4": p["id_tiers_cl4"],
                    "comptes_rattaches": sorted(p["_comptes"]),
                    "est_divers": p["est_divers"],
                    "actif": p["actif"],
                    "nb_mouvements": p["nb_mouvements"],
                    "nb_operations": len(p["_ops"]),
                    "total_charges": arrondir_montant(p["_charges"]),
                    "total_produits": arrondir_montant(p["_produits"]),
                    "solde_cl4": arrondir_montant(p["_solde_cl4"]),
                }
            )

        # Tri : d'abord ceux avec mouvements (du plus volumineux au moins volumineux), puis les autres A-Z, Divers à part en bas si vide
        resultats.sort(
            key=lambda x: (
                x["est_divers"],
                0 if x["nb_mouvements"] > 0 else 1,
                -abs(Decimal(str(x["total_charges"])) + Decimal(str(x["total_produits"]))),
                x["nom"].lower(),
            )
        )
        return resultats
    finally:
        conn.close()


def lister_comptes_partenaire(
    id_partenaire: int,
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
) -> list[dict]:
    """
    Retourne la ventilation par compte (classes 4, 6 et 7) pour un partenaire :
      - compte auxiliaire cl. 4 éventuellement lié (même sans mouvement)
      - tous les comptes utilisés sur ses mouvements (avec compteurs période & historique total)
      - totaux Débit, Crédit et Net calculés en Decimal sur la période demandée.
    """
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    iso_deb = _date_fr_vers_iso(date_debut)
    iso_fin = _date_fr_vers_iso(date_fin)

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT id_tiers_cl4 FROM repertoire_tiers WHERE id_partenaire = ?;",
            (int(id_partenaire),),
        )
        row_p = cursor.fetchone()
        if row_p is None:
            return []
        cpt_cl4_lie = None

        comptes_map: dict[str, dict] = {}

        # Historique global par compte (tous exercices)
        cursor.execute(
            """
            SELECT m.id_compte, COUNT(mp.id_mouvement) AS nb_tot
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            WHERE mp.id_partenaire = ?
            GROUP BY m.id_compte;
            """,
            (int(id_partenaire),),
        )
        for r in cursor.fetchall():
            cpt = str(r["id_compte"] or "").strip()
            if not cpt:
                continue
            if cpt not in comptes_map:
                comptes_map[cpt] = {
                    "id_compte": cpt,
                    "est_compte_cl4_lie": (cpt == cpt_cl4_lie),
                    "nb_mouvements_periode": 0,
                    "nb_mouvements_total": int(r["nb_tot"]),
                    "_debit": ZERO_DECIMAL,
                    "_credit": ZERO_DECIMAL,
                }
            else:
                comptes_map[cpt]["nb_mouvements_total"] = int(r["nb_tot"])

        # Cumuls sur l'exercice / période
        clauses = ["o.annee = ?", "mp.id_partenaire = ?"]
        params: list = [ex_cible, int(id_partenaire)]
        expr_iso = "substr(o.date_op, 7, 4) || '-' || substr(o.date_op, 4, 2) || '-' || substr(o.date_op, 1, 2)"
        if iso_deb:
            clauses.append(f"{expr_iso} >= ?")
            params.append(iso_deb)
        if iso_fin:
            clauses.append(f"{expr_iso} <= ?")
            params.append(iso_fin)

        cursor.execute(
            f"""
            SELECT m.id_compte, m.debit, m.credit
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN operations o ON m.id_op = o.id_op
            WHERE {' AND '.join(clauses)};
            """,
            params,
        )
        for r in cursor.fetchall():
            cpt = str(r["id_compte"] or "").strip()
            if cpt not in comptes_map:
                continue
            comptes_map[cpt]["nb_mouvements_periode"] += 1
            comptes_map[cpt]["_debit"] += vers_decimal(r["debit"])
            comptes_map[cpt]["_credit"] += vers_decimal(r["credit"])

        # Récupération des libellés dans le plan de comptes de l'exercice
        libelles: dict[str, str] = {}
        if comptes_map:
            placeholders = ",".join("?" for _ in comptes_map)
            cursor.execute(
                f"""
                SELECT id_compte, libelle
                FROM plan_de_comptes
                WHERE annee = ? AND id_compte IN ({placeholders});
                """,
                [ex_cible, *comptes_map.keys()],
            )
            libelles = {str(r["id_compte"]): str(r["libelle"]) for r in cursor.fetchall()}

        resultats = []
        for cpt in sorted(comptes_map.keys()):
            d = comptes_map[cpt]
            deb = d["_debit"]
            cred = d["_credit"]
            net = (cred - deb) if cpt.startswith("7") else (deb - cred)
            resultats.append(
                {
                    "id_compte": cpt,
                    "libelle_compte": libelles.get(cpt, ""),
                    "est_compte_cl4_lie": d["est_compte_cl4_lie"],
                    "nb_mouvements_periode": d["nb_mouvements_periode"],
                    "nb_mouvements_total": d["nb_mouvements_total"],
                    "total_debit": arrondir_montant(deb),
                    "total_credit": arrondir_montant(cred),
                    "montant_net": arrondir_montant(net),
                }
            )
        return resultats
    finally:
        conn.close()


def lister_mouvements_partenaire(
    id_partenaire: int,
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    id_compte: str | None = None,
) -> list[dict]:
    """Retourne le détail chronologique de tous les mouvements associés à un partenaire (filtrable par compte)."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    iso_deb = _date_fr_vers_iso(date_debut)
    iso_fin = _date_fr_vers_iso(date_fin)

    clauses = ["o.annee = ?", "mp.id_partenaire = ?"]
    params: list = [ex_cible, int(id_partenaire)]
    expr_iso = "substr(o.date_op, 7, 4) || '-' || substr(o.date_op, 4, 2) || '-' || substr(o.date_op, 1, 2)"
    if iso_deb:
        clauses.append(f"{expr_iso} >= ?")
        params.append(iso_deb)
    if iso_fin:
        clauses.append(f"{expr_iso} <= ?")
        params.append(iso_fin)
    if id_compte and str(id_compte).strip():
        clauses.append("m.id_compte = ?")
        params.append(str(id_compte).strip())

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            f"""
            SELECT
                m.id_mouvement,
                m.id_op,
                o.num_piece,
                o.date_op,
                o.libelle AS libelle_op,
                m.id_compte,
                COALESCE(p.libelle, '') AS libelle_compte,
                m.debit,
                m.credit
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN plan_de_comptes p ON p.id_compte = m.id_compte AND p.annee = o.annee
            WHERE {' AND '.join(clauses)}
            ORDER BY {expr_iso} DESC, o.num_piece DESC, m.id_mouvement ASC;
            """,
            params,
        )
        return [dict(r) for r in cursor.fetchall()]
    finally:
        conn.close()


def lister_id_ops_partenaire(
    id_partenaire: int, annee: int | None = None
) -> set[int]:
    """Retourne l'ensemble des id_op de l'exercice contenant au moins un mouvement lié à ce partenaire."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT DISTINCT m.id_op
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN operations o ON m.id_op = o.id_op
            WHERE o.annee = ? AND mp.id_partenaire = ?;
            """,
            (ex_cible, int(id_partenaire)),
        )
        return {int(r["id_op"]) for r in cursor.fetchall()}
    finally:
        conn.close()


def lister_comptes_habituels_partenaire(
    id_partenaire: int,
    annee: int | None = None,
    id_mouvement_exclu: int | None = None,
) -> list[dict]:
    """
    Retourne les comptes (4, 6, 7) déjà associés à ce partenaire (tous exercices confondus),
    triés par fréquence décroissante, filtrés sur les comptes imputables du plan de l'exercice.
    """
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        clause_exclu = "AND m.id_mouvement != ?" if id_mouvement_exclu is not None else ""
        params: list = [int(id_partenaire)]
        if id_mouvement_exclu is not None:
            params.append(int(id_mouvement_exclu))
        params.append(ex_cible)

        cursor.execute(
            f"""
            SELECT
                m.id_compte,
                p.libelle AS libelle_compte,
                COUNT(mp.id_mouvement) AS nb_utilisations
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN plan_de_comptes p ON p.id_compte = m.id_compte AND p.annee = ?
            WHERE mp.id_partenaire = ?
              AND p.est_racine = 0
              {clause_exclu}
            GROUP BY m.id_compte, p.libelle
            ORDER BY nb_utilisations DESC, m.id_compte ASC;
            """,
            (
                (ex_cible, int(id_partenaire), int(id_mouvement_exclu))
                if id_mouvement_exclu is not None
                else (ex_cible, int(id_partenaire))
            ),
        )
        return [
            {
                "id_compte": str(r["id_compte"]),
                "libelle_compte": str(r["libelle_compte"] or ""),
                "nb_utilisations": int(r["nb_utilisations"]),
            }
            for r in cursor.fetchall()
            if compte_eligible_suivi_tiers(str(r["id_compte"]))
        ]
    finally:
        conn.close()


def verifier_coherence_compte_tiers(
    id_partenaire: int,
    id_compte: str,
    annee: int | None = None,
    id_mouvement_exclu: int | None = None,
) -> dict | None:
    """
    Vérifie si l'imputation d'un tiers sur id_compte est cohérente avec son historique.
    Retourne None si tout est normal (Divers, 1er mouvement du tiers, ou compte déjà connu),
    ou un dictionnaire d'alerte détaillé avec les comptes habituels du tiers.
    """
    cpt = str(id_compte or "").strip()
    if not compte_eligible_suivi_tiers(cpt):
        return None

    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    part = obtenir_partenaire(id_partenaire)
    if part is None or int(part["est_divers"]) == 1:
        return None

    habituels = lister_comptes_habituels_partenaire(
        id_partenaire, annee=ex_cible, id_mouvement_exclu=id_mouvement_exclu
    )
    if not habituels:
        return None

    if any(h["id_compte"] == cpt for h in habituels):
        return None

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT libelle FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
            (cpt, ex_cible),
        )
        row_c = cursor.fetchone()
        lib_cpt = str(row_c["libelle"]) if row_c else ""
    finally:
        conn.close()

    return {
        "id_partenaire": int(part["id_partenaire"]),
        "nom_tiers": str(part["nom"]),
        "id_compte": cpt,
        "libelle_compte": lib_cpt,
        "comptes_habituels": habituels,
    }


def corriger_compte_mouvement(
    id_mouvement: int, nouveau_compte: str
) -> tuple[bool, str]:
    """Corrige le compte imputé d'un mouvement existant (vérifie clôture, rapprochement, lettrage et plan)."""
    cpt = str(nouveau_compte or "").strip()
    if len(cpt) != 5 or not cpt.isdigit():
        return False, "Numéro de compte invalide (5 chiffres requis)."

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            """
            SELECT m.id_compte, m.est_rapproche, o.annee, mt.code_lettrage
            FROM mouvements m
            JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN mouvements_tiers mt ON mt.id_mouvement = m.id_mouvement
            WHERE m.id_mouvement = ?;
            """,
            (int(id_mouvement),),
        )
        row = cursor.fetchone()
        if row is None:
            conn.rollback()
            return False, "Mouvement introuvable."

        annee_mvt = int(row["annee"])
        if exercice_est_cloture(annee_mvt):
            conn.rollback()
            return False, f"Action refusée : l'exercice {annee_mvt} est clôturé."
        if int(row["est_rapproche"] or 0) == 1:
            conn.rollback()
            return False, "Action refusée : ce mouvement est déjà rapproché."
        if row["code_lettrage"]:
            conn.rollback()
            return False, "Action refusée : ce mouvement est déjà lettré."

        cursor.execute(
            "SELECT est_racine, libelle FROM plan_de_comptes WHERE id_compte = ? AND annee = ?;",
            (cpt, annee_mvt),
        )
        row_p = cursor.fetchone()
        if row_p is None or int(row_p["est_racine"]) != 0:
            conn.rollback()
            return (
                False,
                f"Le compte {cpt} n'existe pas (ou n'est pas imputable) dans le plan {annee_mvt}.",
            )

        cursor.execute(
            "UPDATE mouvements SET id_compte = ? WHERE id_mouvement = ?;",
            (cpt, int(id_mouvement)),
        )
        conn.commit()
        return True, f"Compte corrigé vers {cpt} ({row_p['libelle']})."
    except Exception as e:
        conn.rollback()
        return False, f"Erreur SQL lors de la correction du compte : {e}"
    finally:
        conn.close()


_MOTS_VIDES_LIBELLE = frozenset(
    {
        "les",
        "des",
        "une",
        "aux",
        "pour",
        "par",
        "sur",
        "avec",
        "sans",
        "dans",
        "chez",
        "mois",
        "facture",
        "factures",
        "reglement",
        "paiement",
        "achat",
        "achats",
        "virement",
        "prelevement",
        "especes",
        "carte",
        "cheque",
        "mensuel",
        "mensuelle",
        "annuel",
        "annuelle",
    }
)


def _racine_mot(mot: str) -> str:
    """Réduit un pluriel simple ('alimentaires' -> 'alimentaire') pour fiabiliser le matching."""
    if len(mot) >= 5 and mot.endswith(("s", "x")):
        return mot[:-1]
    return mot


def _extraire_mots_significatifs(texte: str | None) -> set[str]:
    """Extrait les mots significatifs normalisés (>= 3 car., hors chiffres purs et mots vides)."""
    norm = normaliser_nom_tiers(texte)
    if not norm:
        return set()
    mots: set[str] = set()
    for token in norm.split():
        if len(token) < 3 or token.isdigit():
            continue
        if token in _MOTS_VIDES_LIBELLE:
            continue
        mots.add(_racine_mot(token))
    return mots


def lister_suggestions_tiers_pour_libelle(
    libelle_op: str | None, annee: int | None = None
) -> dict:
    """
    Construit les suggestions intelligentes de tiers à partir du libellé de l'écriture
    en combinant :
      1. Correspondance directe nom du tiers <-> libellé saisi
      2. Apprentissage sur l'historique des écritures passées (tous exercices confondus)
    Retourne un dictionnaire directement compatible avec demander_tiers_mouvement_popup.
    """
    lib_str = str(libelle_op or "").strip()
    mots_lib = _extraire_mots_significatifs(lib_str)
    cle_lib = cle_canonique_tiers(lib_str)

    conn = get_connection()
    cursor = conn.cursor()
    try:
        tiers_divers = obtenir_ou_creer_tiers_divers(conn)
        conn.commit()

        cursor.execute(
            """
            SELECT id_partenaire, nom, id_tiers_cl4, est_divers, actif
            FROM repertoire_tiers
            WHERE actif = 1 AND est_divers = 0
            ORDER BY nom COLLATE NOCASE ASC;
            """
        )
        actifs = [dict(r) for r in cursor.fetchall()]
        if not actifs or (not mots_lib and not cle_lib):
            autres = [dict(a, nb_utilisations=0) for a in actifs]
            return {
                "tiers_cl4_preselectionne": None,
                "utilises_compte": [],
                "autres_tiers": autres,
                "tiers_divers": tiers_divers,
            }

        scores: dict[int, float] = {int(a["id_partenaire"]): 0.0 for a in actifs}
        nb_matches: dict[int, int] = {int(a["id_partenaire"]): 0 for a in actifs}

        # 1. Signal direct : nom du tiers présent dans le libellé saisi
        for a in actifs:
            pid = int(a["id_partenaire"])
            cle_nom = cle_canonique_tiers(a["nom"])
            mots_nom = _extraire_mots_significatifs(a["nom"])
            if len(cle_nom) >= 3 and cle_nom in cle_lib:
                scores[pid] += 10.0
            elif mots_nom and mots_lib:
                communs_dir = mots_nom & mots_lib
                if communs_dir:
                    scores[pid] += 8.0 * (len(communs_dir) / len(mots_nom))
                else:
                    # Tolérance faute de frappe sur un mot du nom du tiers
                    for mn in mots_nom:
                        if len(mn) >= 4 and any(
                            distance_levenshtein(mn, ml) <= 1 for ml in mots_lib if len(ml) >= 4
                        ):
                            scores[pid] += 6.0
                            break

        # 2. Signal d'apprentissage historique : opérations passées partageant des mots significatifs
        if mots_lib:
            cursor.execute(
                """
                SELECT DISTINCT o.id_op, o.libelle, mp.id_partenaire
                FROM mouvements_partenaires mp
                JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
                JOIN operations o ON m.id_op = o.id_op
                JOIN repertoire_tiers r ON mp.id_partenaire = r.id_partenaire
                WHERE r.actif = 1 AND r.est_divers = 0;
                """
            )
            for row in cursor.fetchall():
                pid = int(row["id_partenaire"])
                if pid not in scores:
                    continue
                mots_histo = _extraire_mots_significatifs(row["libelle"])
                if not mots_histo:
                    continue
                communs = mots_lib & mots_histo
                if communs:
                    couverture = len(communs) / len(mots_lib)
                    scores[pid] += 2.0 * couverture
                    nb_matches[pid] += 1

        suggeres: list[dict] = []
        autres: list[dict] = []
        for a in actifs:
            pid = int(a["id_partenaire"])
            d = dict(a)
            d["nb_utilisations"] = nb_matches[pid]
            if scores[pid] > 0.0:
                d["_score"] = scores[pid]
                suggeres.append(d)
            else:
                autres.append(d)

        suggeres.sort(key=lambda x: (-x["_score"], -x["nb_utilisations"], x["nom"].lower()))
        for s in suggeres:
            s.pop("_score", None)

        return {
            "tiers_cl4_preselectionne": None,
            "utilises_compte": suggeres,
            "autres_tiers": autres,
            "tiers_divers": tiers_divers,
        }
    finally:
        conn.close()
