"""Logique métier et requêtes SQL des Utilisateurs et du Journal d'audit (codes AAA001)."""

from datetime import datetime
import hashlib
import hmac
import os
import sqlite3

import core.session as session
from core.bdd import get_connection

MAX_LONGUEUR_IDENTIFIANT = 10
PBKDF2_ITERATIONS = 120_000
LOGIN_ADMIN = "admin"


def est_administrateur(login: str | None = None) -> bool:
    """Retourne True uniquement si l'utilisateur donné (ou connecté) est le compte 'admin'."""
    cible = login if login is not None else session.obtenir_utilisateur_actif()
    return str(cible or "").strip() == LOGIN_ADMIN

# Mapping des catégories métier -> 1re lettre du code AAA001 (les 2 lettres suivantes
# s'incrémentent de AA à ZZ après 999 : ex. EAA001..EAA999 -> EAB001..EZZ999 = 675 324 codes/exercice)
LETTRES_AUDIT: dict[str, str] = {
    "CONNEXION": "C",
    "UTILISATEUR": "U",
    "ECRITURE": "E",
    "IMMOBILISATION": "I",
    "PLAN": "P",
    "TIERS": "T",
    "ABONNEMENT": "A",
    "BANQUE": "B",
    "BUDGET": "G",
    "EXERCICE": "X",
    "SAUVEGARDE": "S",
    "REFERENTIEL": "R",
    "DEBUG": "D",
    "AUTRE": "Z",
}

_ALIAS_CATEGORIES_AUDIT: dict[str, str] = {
    "CLOTURE": "EXERCICE",
}

MAX_CODES_PAR_LETTRE = 26 * 26 * 999  # 675 324 codes (AA001..ZZ999)


def _normaliser_lettre_audit(categorie_ou_lettre: str) -> tuple[str, str]:
    """Retourne (categorie, premiere_lettre). Toute catégorie non listée bascule en ('AUTRE', 'Z')."""
    cle = (categorie_ou_lettre or "AUTRE").strip().upper()
    cle = _ALIAS_CATEGORIES_AUDIT.get(cle, cle)
    if cle in LETTRES_AUDIT:
        return cle, LETTRES_AUDIT[cle]
    if len(cle) == 1 and cle.isalpha():
        for cat, let in LETTRES_AUDIT.items():
            if let == cle:
                return cat, let
    return "AUTRE", LETTRES_AUDIT["AUTRE"]


def encoder_code_audit(lettre: str, index_seq: int) -> str:
    """Encode un index 1..675324 en code 6 caractères AAA001 (ex. 1 -> EAA001, 1000 -> EAB001)."""
    if index_seq < 1 or index_seq > MAX_CODES_PAR_LETTRE:
        raise ValueError(f"Index de code d'audit hors bornes : {index_seq}")
    zero_based = index_seq - 1
    num = (zero_based % 999) + 1
    bloc_lettres = zero_based // 999
    l2 = chr(ord("A") + (bloc_lettres // 26))
    l3 = chr(ord("A") + (bloc_lettres % 26))
    return f"{lettre}{l2}{l3}{num:03d}"


def decoder_index_code_audit(code_op: str, lettre: str) -> int:
    """Décode un code AAA001 (commençant par `lettre`) en son index séquentiel (0 si invalide)."""
    code = str(code_op or "").strip().upper()
    if (
        len(code) != 6
        or code[0] != lettre
        or not ("A" <= code[1] <= "Z" and "A" <= code[2] <= "Z")
        or not code[3:].isdigit()
    ):
        return 0
    num = int(code[3:])
    if num < 1 or num > 999:
        return 0
    bloc_lettres = (ord(code[1]) - ord("A")) * 26 + (ord(code[2]) - ord("A"))
    return bloc_lettres * 999 + num


def hacher_mot_de_passe(mot_de_passe: str) -> str:
    """Hache un mot de passe en PBKDF2-HMAC-SHA256 avec sel aléatoire de 16 octets."""
    sel = os.urandom(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        mot_de_passe.encode("utf-8"),
        sel,
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${sel.hex()}${dk.hex()}"


def verifier_mot_de_passe(mot_de_passe: str, mdp_hash: str) -> bool:
    """Vérifie un mot de passe en temps constant contre son empreinte PBKDF2-SHA256."""
    try:
        algo, sel_hex, hash_hex = str(mdp_hash).split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        sel = bytes.fromhex(sel_hex)
        attendu = bytes.fromhex(hash_hex)
    except Exception:
        return False

    calcule = hashlib.pbkdf2_hmac(
        "sha256",
        str(mot_de_passe).encode("utf-8"),
        sel,
        PBKDF2_ITERATIONS,
    )
    return hmac.compare_digest(calcule, attendu)


def valider_login_et_mdp(
    login: str | None = None, mot_de_passe: str | None = None
) -> tuple[bool, str]:
    """Valide les contraintes de longueur (1 à 10 caractères, tout caractère autorisé)."""
    if login is not None:
        if not login or len(login) > MAX_LONGUEUR_IDENTIFIANT:
            return (
                False,
                f"Le login doit contenir entre 1 et {MAX_LONGUEUR_IDENTIFIANT} caractères.",
            )
    if mot_de_passe is not None:
        if not mot_de_passe or len(mot_de_passe) > MAX_LONGUEUR_IDENTIFIANT:
            return (
                False,
                f"Le mot de passe doit contenir entre 1 et {MAX_LONGUEUR_IDENTIFIANT} caractères.",
            )
    return True, ""


def enregistrer_audit(
    categorie_ou_lettre: str,
    action: str,
    details: str = "",
    id_op: int | None = None,
    utilisateur: str | None = None,
    annee: int | None = None,
) -> str:
    """Enregistre une ligne d'audit avec un code séquentiel AAA001 renouvelé par exercice.

    Exemples : EAA001..EAA999 -> EAB001..EZZ999 (Écritures), CAA001 (Connexions), IAA001 (Immos).
    """
    categorie, lettre = _normaliser_lettre_audit(categorie_ou_lettre)
    user = (utilisateur or session.obtenir_utilisateur_actif() or "SYSTEME").strip()
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    conn = None
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE;")
        rows = cursor.execute(
            "SELECT code_op FROM journal_audit WHERE annee = ? AND code_op LIKE ?;",
            (ex_cible, f"{lettre}%"),
        ).fetchall()
        max_idx = 0
        for r in rows:
            idx = decoder_index_code_audit(r["code_op"], lettre)
            if idx > max_idx:
                max_idx = idx
        code_op = encoder_code_audit(lettre, max_idx + 1)

        cursor.execute(
            """
            INSERT INTO journal_audit (
                annee, code_op, horodatage, utilisateur, categorie, action, id_op, details
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                ex_cible,
                code_op,
                now_str,
                user,
                categorie,
                str(action or "").strip(),
                id_op,
                str(details or "").strip(),
            ),
        )
        conn.commit()
        return code_op
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        return ""
    finally:
        if conn is not None:
            conn.close()


def lister_journal_audit(
    filtre_utilisateur: str = "",
    filtre_code: str = "",
    annee: int | None = None,
    limite: int = 500,
) -> list[dict]:
    """Retourne les entrées du journal d'audit (les plus récentes en premier)."""
    conn = get_connection()
    try:
        clauses: list[str] = []
        params: list = []
        if annee is not None:
            clauses.append("annee = ?")
            params.append(int(annee))
        if filtre_utilisateur and filtre_utilisateur.strip():
            clauses.append("LOWER(utilisateur) LIKE ?")
            params.append(f"%{filtre_utilisateur.strip().lower()}%")
        if filtre_code and filtre_code.strip():
            f_up = f"%{filtre_code.strip().upper()}%"
            clauses.append("(UPPER(code_op) LIKE ? OR UPPER(action) LIKE ? OR UPPER(details) LIKE ?)")
            params.extend([f_up, f_up, f_up])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limite))
        rows = conn.execute(
            f"""
            SELECT * FROM journal_audit
            {where_sql}
            ORDER BY id_audit DESC
            LIMIT ?;
            """,
            tuple(params),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def compter_utilisateurs(actifs_uniquement: bool = False) -> int:
    """Compte les utilisateurs enregistrés en base."""
    conn = get_connection()
    try:
        sql = (
            "SELECT COUNT(*) AS nb FROM utilisateurs WHERE actif = 1;"
            if actifs_uniquement
            else "SELECT COUNT(*) AS nb FROM utilisateurs;"
        )
        row = conn.execute(sql).fetchone()
        return int(row["nb"]) if row else 0
    finally:
        conn.close()


def lister_utilisateurs(actifs_uniquement: bool = False) -> list[dict]:
    """Retourne les utilisateurs (tous ou uniquement les actifs) ordonnés par login."""
    conn = get_connection()
    try:
        where_sql = "WHERE actif = 1" if actifs_uniquement else ""
        rows = conn.execute(
            f"""
            SELECT id_utilisateur, login, actif, date_creation
            FROM utilisateurs
            {where_sql}
            ORDER BY LOWER(login) ASC;
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def creer_utilisateur(
    login: str, mot_de_passe: str, journaliser: bool = True
) -> tuple[bool, str, int | None]:
    """Crée un nouvel utilisateur (login & mot de passe : 1 à 10 caractères, tout autorisé)."""
    ok_v, msg_v = valider_login_et_mdp(login=login, mot_de_passe=mot_de_passe)
    if not ok_v:
        return False, msg_v, None

    mdp_hash = hacher_mot_de_passe(mot_de_passe)
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        cursor.execute(
            """
            INSERT INTO utilisateurs (login, mdp_hash, actif, date_creation)
            VALUES (?, ?, 1, ?);
            """,
            (login, mdp_hash, now_str),
        )
        new_id = cursor.lastrowid
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return False, f"L'utilisateur '{login}' existe déjà.", None
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la création de l'utilisateur : {exc}", None
    finally:
        conn.close()

    if journaliser:
        enregistrer_audit(
            "UTILISATEUR",
            "CREATION_USER",
            f"Création du compte '{login}'",
        )
    return True, f"Utilisateur '{login}' créé avec succès.", new_id


def tenter_connexion_auto_admin() -> tuple[bool, str]:
    """Connecte automatiquement le compte 'admin' si l'option locale DEV/TEST est active."""
    import core.parametres as parametres

    if not parametres.auto_login_admin_est_actif():
        return False, ""

    utilisateurs_actifs = lister_utilisateurs(actifs_uniquement=True)
    if not any(u["login"] == "admin" for u in utilisateurs_actifs):
        return False, ""

    env = parametres.obtenir_nom_environnement() or "DEV/TEST"
    session.definir_utilisateur_actif("admin")
    enregistrer_audit(
        "CONNEXION",
        "CONNEXION_AUTO_ADMIN",
        f"Connexion automatique en admin (environnement {env})",
        utilisateur="admin",
    )
    return True, "admin"


def authentifier_utilisateur(
    login: str, mot_de_passe: str, journaliser: bool = True
) -> tuple[bool, str, dict | None]:
    """Vérifie le couple login / mot de passe et journalise la connexion (CONxxx)."""
    if not login or not mot_de_passe:
        return False, "Login et mot de passe obligatoires.", None

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM utilisateurs WHERE login = ?;",
            (login,),
        ).fetchone()
    finally:
        conn.close()

    if not row:
        if journaliser:
            enregistrer_audit(
                "CONNEXION",
                "ECHEC_CONNEXION",
                f"Login inconnu : '{login}'",
                utilisateur=login[:10],
            )
        return False, "Identifiant ou mot de passe incorrect.", None

    if int(row["actif"]) != 1:
        if journaliser:
            enregistrer_audit(
                "CONNEXION",
                "COMPTE_INACTIF",
                f"Tentative sur compte désactivé '{login}'",
                utilisateur=login,
            )
        return False, f"Le compte '{login}' est désactivé.", None

    if not verifier_mot_de_passe(mot_de_passe, row["mdp_hash"]):
        if journaliser:
            enregistrer_audit(
                "CONNEXION",
                "ECHEC_CONNEXION",
                f"Mot de passe erroné pour '{login}'",
                utilisateur=login,
            )
        return False, "Identifiant ou mot de passe incorrect.", None

    user_dict = {
        "id_utilisateur": int(row["id_utilisateur"]),
        "login": row["login"],
        "actif": int(row["actif"]),
        "date_creation": row["date_creation"],
    }
    if journaliser:
        enregistrer_audit(
            "CONNEXION",
            "CONNEXION",
            f"Ouverture de session ({row['login']})",
            utilisateur=row["login"],
        )
    return True, f"Bienvenue {row['login']} !", user_dict


def changer_mot_de_passe(
    id_utilisateur: int, nouveau_mdp: str
) -> tuple[bool, str]:
    """Modifie le mot de passe d'un utilisateur existant."""
    ok_v, msg_v = valider_login_et_mdp(mot_de_passe=nouveau_mdp)
    if not ok_v:
        return False, msg_v

    mdp_hash = hacher_mot_de_passe(nouveau_mdp)
    conn = get_connection()
    cursor = conn.cursor()
    try:
        row = cursor.execute(
            "SELECT login FROM utilisateurs WHERE id_utilisateur = ?;",
            (id_utilisateur,),
        ).fetchone()
        if not row:
            return False, "Utilisateur introuvable."
        cursor.execute(
            "UPDATE utilisateurs SET mdp_hash = ? WHERE id_utilisateur = ?;",
            (mdp_hash, id_utilisateur),
        )
        conn.commit()
        login_cible = row["login"]
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur : {exc}"
    finally:
        conn.close()

    enregistrer_audit(
        "UTILISATEUR",
        "MODIF_MDP",
        f"Changement de mot de passe pour '{login_cible}'",
    )
    return True, f"Mot de passe de '{login_cible}' mis à jour."


def basculer_actif_utilisateur(
    id_utilisateur: int, login_courant: str | None = None
) -> tuple[bool, str]:
    """Active ou désactive un compte (interdit sur soi-même ou sur le dernier compte actif)."""
    user_actif = login_courant or session.obtenir_utilisateur_actif()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        row = cursor.execute(
            "SELECT login, actif FROM utilisateurs WHERE id_utilisateur = ?;",
            (id_utilisateur,),
        ).fetchone()
        if not row:
            return False, "Utilisateur introuvable."

        login_cible = row["login"]
        est_actif = int(row["actif"]) == 1
        if est_actif:
            if login_cible == user_actif:
                return False, "Impossible de désactiver votre propre compte connecté."
            nb_actifs = cursor.execute(
                "SELECT COUNT(*) AS nb FROM utilisateurs WHERE actif = 1;"
            ).fetchone()["nb"]
            if nb_actifs <= 1:
                return False, "Impossible de désactiver le dernier utilisateur actif."

        nouveau = 0 if est_actif else 1
        cursor.execute(
            "UPDATE utilisateurs SET actif = ? WHERE id_utilisateur = ?;",
            (nouveau, id_utilisateur),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur : {exc}"
    finally:
        conn.close()

    etat_txt = "activé" if nouveau == 1 else "désactivé"
    enregistrer_audit(
        "UTILISATEUR",
        "STATUT_USER",
        f"Compte '{login_cible}' {etat_txt}",
    )
    return True, f"Utilisateur '{login_cible}' {etat_txt}."


def supprimer_utilisateur(
    id_utilisateur: int, login_courant: str | None = None
) -> tuple[bool, str]:
    """Supprime un utilisateur (interdit sur soi-même ou sur le dernier compte actif)."""
    user_actif = login_courant or session.obtenir_utilisateur_actif()
    conn = get_connection()
    cursor = conn.cursor()
    try:
        row = cursor.execute(
            "SELECT login, actif FROM utilisateurs WHERE id_utilisateur = ?;",
            (id_utilisateur,),
        ).fetchone()
        if not row:
            return False, "Utilisateur introuvable."

        login_cible = row["login"]
        if login_cible == user_actif:
            return False, "Impossible de supprimer votre propre compte connecté."
        if int(row["actif"]) == 1:
            nb_actifs = cursor.execute(
                "SELECT COUNT(*) AS nb FROM utilisateurs WHERE actif = 1;"
            ).fetchone()["nb"]
            if nb_actifs <= 1:
                return False, "Impossible de supprimer le dernier utilisateur actif."

        cursor.execute(
            "DELETE FROM utilisateurs WHERE id_utilisateur = ?;",
            (id_utilisateur,),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur : {exc}"
    finally:
        conn.close()

    enregistrer_audit(
        "UTILISATEUR",
        "SUPPR_USER",
        f"Suppression du compte '{login_cible}'",
    )
    return True, f"Utilisateur '{login_cible}' supprimé."
