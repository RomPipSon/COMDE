"""Initialisation d'une base de test réaliste sur période choisie & mode Défi d'audit.

Ce module permet à l'administrateur (Menu 8 Debug) de générer en un clic une comptabilité
cohérente, équilibrée et réaliste (banque principale, caisse, bilan d'ouverture, écritures
avec moyens de paiement, tiers avec échéances et lettrage, abonnements, immobilisation,
budget prévisionnel cohérent sur la période, relevé bancaire assorti) et d'y dissimuler
optionnellement de 1 à 6 erreurs comptables mémorisées pour un jeu d'audit en temps réel.
"""

from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
import json
import random

import core.bdd as bdd
import core.session as session
from modules.banque.banques_data import enregistrer_controle_bancaire
from modules.comptabilite.abonnements_data import creer_abonnement
from modules.comptabilite.immobilisations_data import creer_immobilisation
from modules.comptabilite.journal_data import obtenir_prochain_num_piece
from modules.debug_data import (
    injecter_comptes_bancaires_debug,
    reinitialiser_base_pour_tests,
)
from modules.tiers.tiers_data import (
    lettrer_mouvements_manuellement,
    synchroniser_tiers_depuis_plan,
)
from utils.montants import arrondir_decimal


def to_float(valeur) -> float:
    """Convertit un montant en float arrondi au centime via Decimal."""
    return float(arrondir_decimal(valeur))


CODES_ANOMALIES_CONTROLE: tuple[str, ...] = (
    "DOUBLON_JOURNAL",
    "COMPTE_ENVERS",
    "TIERS_RETARD",
    "TIERS_SOLDE_NON_LETTRE",
    "TIERS_SANS_ECHEANCE",
    "RELEVE_BANQUE_OUBLIE",
    "COMPTE_ATTENTE_471",
    "VIREMENT_INTERNE_580",
    "SUSPENS_BANCAIRE_ANCIEN",
    "ABONNEMENT_EN_RETARD",
    "PIECE_SANS_LIBELLE",
    "IMMO_SANS_FICHE",
    "TIERS_IMPUTATION_ATYPIQUE",
    "ENVELOPPE_NON_RAPATRIEE",
    "PETIT_ECART_BANCAIRE_OFX",
    "SANTE_NON_LETTREE",
)

CODES_ANOMALIES_SILENCIEUSES: tuple[str, ...] = (
    "FAUX_A_NOUVEAU",
    "IMPUTATION_ERRONEE",
    "ERREUR_ZERO_EN_TROP",
    "MOYEN_PAIEMENT_MANQUANT",
    "EMPRUNT_NON_VENTILE",
    "EPARGNE_EN_CHARGE",
    "NOTE_ALERTE_PROVISOIRE",
    "RETRAIT_DAB_EN_CHARGE",
    "IMMO_PASSEE_EN_CHARGE",
    "INTERETS_EN_CAPITAL",
    "AVOIR_INVERSE_CAISSE",
    "DOUBLON_REF_FACTURE",
    "TIERS_DOUBLON_ORTHOGRAPHE",
    "PAIE_MAL_VENTILEE",
    "EMPRUNT_ASSURANCE_OUBLIEE",
)

NB_ERREURS_CONTROLE_MAX = len(CODES_ANOMALIES_CONTROLE)
NB_ERREURS_SILENCIEUSES_MAX = len(CODES_ANOMALIES_SILENCIEUSES)
NB_ERREURS_DEFI_MAX = NB_ERREURS_CONTROLE_MAX + NB_ERREURS_SILENCIEUSES_MAX


def _date_fr(annee: int, mois: int, jour: int) -> str:
    """Construit une date JJ/MM/AAAA sécurisée (borne le jour à la fin du mois)."""
    import calendar

    dernier_jour = calendar.monthrange(annee, mois)[1]
    j = max(1, min(jour, dernier_jour))
    return f"{j:02d}/{mois:02d}/{annee:04d}"


def _date_aleatoire(
    annee: int, mois_debut: int, mois_fin: int, jour_min: int = 2, jour_max: int = 26
) -> str:
    """Tire une date aléatoire réaliste dans la période [mois_debut..mois_fin]."""
    m = random.randint(mois_debut, mois_fin)
    j = random.randint(jour_min, jour_max)
    return _date_fr(annee, m, j)


def _montant_aleatoire(
    mini: int, maxi: int, centimes: tuple[float, ...] = (0.0, 0.2, 0.4, 0.5, 0.8, 0.9)
) -> float:
    """Tire un montant réaliste au centime près dans [mini..maxi]."""
    entier = random.randint(mini, maxi)
    cts = random.choice(centimes)
    return to_float(entier + cts)


def _assurer_compte_existe(
    cursor,
    annee: int,
    id_compte: str,
    libelle: str,
    id_parent: str,
    classe_pcg: int,
    sens_naturel: str,
) -> None:
    """Crée un compte imputable dans le plan de comptes de l'exercice s'il est absent."""
    existant = cursor.execute(
        "SELECT 1 FROM plan_de_comptes WHERE annee = ? AND TRIM(id_compte) = ?;",
        (annee, id_compte),
    ).fetchone()
    if existant:
        return
    cursor.execute(
        """
        INSERT INTO plan_de_comptes
        (id_compte, ancien_compte, libelle, compte_parent, est_racine, classe_pcg, sens_naturel, annee, est_budgetaire)
        VALUES (?, '', ?, ?, 0, ?, ?, ?, 0);
        """,
        (id_compte, libelle, id_parent, classe_pcg, sens_naturel, annee),
    )


def _rapprocher_mvt_banque_seeder(
    cursor,
    id_import: int,
    id_compte_banque: int,
    annee: int,
    date_op: str,
    montant_signe: float,
    libelle_banque: str,
    id_mvt_bnq: int,
    code_rappro: str,
    fitid: str,
    horodatage: str,
) -> float:
    """Ajoute la ligne de relevé bancaire correspondante, la rapproche et ajuste solde_releve_fin."""
    hash_u = hashlib.sha256(
        f"FR7630004000010001234567830|{fitid}".encode("utf-8")
    ).hexdigest()
    cursor.execute(
        """
        INSERT INTO releves_lignes
        (id_import, id_compte_banque, fitid, hash_unique, date_operation, annee,
         montant, type_op, checknum, libelle, memo, est_rapproche, code_rapprochement,
         est_ecarte, est_manuel)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'Relevé test COMDE', 1, ?, 0, 0);
        """,
        (
            id_import,
            id_compte_banque,
            fitid,
            hash_u,
            date_op,
            annee,
            to_float(montant_signe),
            "CREDIT" if montant_signe >= 0 else "DEBIT",
            libelle_banque,
            code_rappro,
        ),
    )
    id_rel = cursor.lastrowid
    cursor.execute(
        "UPDATE mouvements SET est_rapproche = 1 WHERE id_mouvement = ?;",
        (id_mvt_bnq,),
    )
    cursor.execute(
        """
        INSERT INTO rapprochements_banque
        (code_rapprochement, id_releve_ligne, id_mouvement, type_rapprochement,
         ecart_force, commentaire, date_rapprochement)
        VALUES (?, ?, ?, 'AUTO', 0.0, 'Initialisation base de test', ?);
        """,
        (code_rappro, id_rel, id_mvt_bnq, horodatage),
    )
    cursor.execute(
        """
        UPDATE releves_imports
        SET solde_releve_fin = ROUND(solde_releve_fin + ?, 2),
            nb_lignes_total = nb_lignes_total + 1,
            nb_lignes_importees = nb_lignes_importees + 1
        WHERE id_import = ?;
        """,
        (to_float(montant_signe), id_import),
    )
    return to_float(montant_signe)


def _obtenir_ou_creer_partenaire_seeder(cursor, nom: str) -> int:
    """Crée ou récupère un tiers dans repertoire_tiers sur le curseur de la transaction courante."""
    nom_propre = " ".join(str(nom or "").split())
    row = cursor.execute(
        "SELECT id_partenaire FROM repertoire_tiers WHERE nom = ? COLLATE NOCASE;",
        (nom_propre,),
    ).fetchone()
    if row is not None:
        return int(row["id_partenaire"])
    cursor.execute(
        "INSERT INTO repertoire_tiers (nom, id_tiers_cl4, est_divers, actif) VALUES (?, NULL, 0, 1);",
        (nom_propre,),
    )
    return int(cursor.lastrowid)


def _inserer_piece(
    cursor,
    annee: int,
    date_op: str,
    libelle: str,
    lignes: list[tuple[str, float, float]],
    type_op: str = "COURANTE",
    moyen_paiement: str | None = None,
    date_echeance: str | None = None,
    comptes_banque_set: set[str] | None = None,
    commentaire: str = "",
    commentaire_important: int = 0,
    tiers_nom: str | None = None,
) -> tuple[int, dict[str, list[int]]]:
    """Insère une pièce équilibrée avec ses mouvements, moyen de paiement, échéance et commentaire."""
    total_d = sum((arrondir_decimal(d) for _, d, _ in lignes), Decimal("0.00"))
    total_c = sum((arrondir_decimal(c) for _, _, c in lignes), Decimal("0.00"))
    if total_d != total_c:
        raise ValueError(
            f"Pièce déséquilibrée '{libelle}' : D={total_d} != C={total_c}"
        )

    num_piece = obtenir_prochain_num_piece(cursor, annee)
    agent = session.obtenir_utilisateur_actif()
    cursor.execute(
        """
        INSERT INTO operations
        (annee, num_piece, date_op, libelle, commentaire, commentaire_important, type_op, cree_par, modifie_par)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            annee,
            num_piece,
            date_op,
            libelle,
            commentaire,
            int(commentaire_important),
            type_op,
            agent,
            agent,
        ),
    )
    id_op = cursor.lastrowid
    ids_par_compte: dict[str, list[int]] = {}
    banques = comptes_banque_set if comptes_banque_set is not None else {"51210"}

    id_partenaire_piece = (
        _obtenir_ou_creer_partenaire_seeder(cursor, tiers_nom) if tiers_nom else None
    )

    for compte, db, cr in lignes:
        cursor.execute(
            """
            INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche)
            VALUES (?, ?, ?, ?, 0);
            """,
            (id_op, compte, to_float(db), to_float(cr)),
        )
        id_mvt = cursor.lastrowid
        ids_par_compte.setdefault(compte, []).append(id_mvt)

        if moyen_paiement and compte in banques:
            cursor.execute(
                """
                INSERT INTO mouvements_moyens_paiement (id_mouvement, moyen_paiement)
                VALUES (?, ?);
                """,
                (id_mvt, moyen_paiement),
            )

        if date_echeance and compte.startswith(("40", "41", "43", "44")):
            cursor.execute(
                """
                INSERT OR REPLACE INTO mouvements_tiers (id_mouvement, date_echeance)
                VALUES (?, ?);
                """,
                (id_mvt, date_echeance),
            )

        if id_partenaire_piece is not None and len(compte) == 5 and compte[0] in ("4", "6", "7"):
            cursor.execute(
                """
                INSERT OR REPLACE INTO mouvements_partenaires (id_mouvement, id_partenaire)
                VALUES (?, ?);
                """,
                (id_mvt, id_partenaire_piece),
            )

    return id_op, ids_par_compte


def _garantir_plan_comptes_pret(annee: int) -> None:
    """Garantit que l'exercice existe et possède le plan de comptes par défaut."""
    bdd.creer_exercice_si_absent(annee)
    conn = bdd.get_connection()
    try:
        nb = conn.execute(
            "SELECT COUNT(*) AS n FROM plan_de_comptes WHERE annee = ?;",
            (annee,),
        ).fetchone()["n"]
    finally:
        conn.close()
    if nb == 0:
        bdd.reinitialiser_et_importer_csv(bdd.DEFAULT_PLAN_COMPTES_CSV, annee)


def _garantir_comptes_bancaires_et_caisse() -> tuple[int, int]:
    """Injecte le compte bancaire principal (51210) et la caisse liquide (53010)."""
    injecter_comptes_bancaires_debug()
    conn = bdd.get_connection()
    cur = conn.cursor()
    try:
        # 1. Compte bancaire principal lié à 51210
        row_bnq = cur.execute(
            """
            SELECT cb.id_compte_banque
            FROM comptes_bancaires cb
            JOIN comptes_bancaires_liaisons l ON l.id_compte_banque = cb.id_compte_banque
            WHERE l.id_compte = '51210' AND cb.actif = 1
            LIMIT 1;
            """
        ).fetchone()
        if row_bnq:
            id_bnq = int(row_bnq["id_compte_banque"])
        else:
            cur.execute(
                """
                INSERT INTO comptes_bancaires
                (nom_banque, libelle, type_compte, iban, bic, code_banque_ofx, numero_compte_ofx, solde_initial, actif, est_principal)
                VALUES ('BNP PARISBAS', 'Compte joint', 'BANQUE', 'FR7630004000010001234567830', '', '30004', '00012345678', 0.0, 1, 1);
                """
            )
            id_bnq = cur.lastrowid
            cur.execute(
                "INSERT OR IGNORE INTO comptes_bancaires_liaisons (id_compte_banque, id_compte) VALUES (?, '51210');",
                (id_bnq,),
            )

        # Marquer ce compte comme compte principal ★
        cur.execute("UPDATE comptes_bancaires SET est_principal = 0;")
        cur.execute(
            "UPDATE comptes_bancaires SET est_principal = 1, actif = 1 WHERE id_compte_banque = ?;",
            (id_bnq,),
        )

        # 2. Caisse liquide liée à 53010
        row_caisse = cur.execute(
            """
            SELECT cb.id_compte_banque
            FROM comptes_bancaires cb
            JOIN comptes_bancaires_liaisons l ON l.id_compte_banque = cb.id_compte_banque
            WHERE l.id_compte = '53010' AND cb.actif = 1
            LIMIT 1;
            """
        ).fetchone()
        if row_caisse:
            id_caisse = int(row_caisse["id_compte_banque"])
        else:
            cur.execute(
                """
                INSERT INTO comptes_bancaires
                (nom_banque, libelle, type_compte, iban, bic, code_banque_ofx, numero_compte_ofx, solde_initial, actif, est_principal)
                VALUES ('CAISSE', 'Porte-monnaie', 'CAISSE', '', '', '', '', 0.0, 1, 0);
                """
            )
            id_caisse = cur.lastrowid
            cur.execute(
                "INSERT OR IGNORE INTO comptes_bancaires_liaisons (id_compte_banque, id_compte) VALUES (?, '53010');",
                (id_caisse,),
            )

        conn.commit()
        return id_bnq, id_caisse
    finally:
        conn.close()


def _generer_budget_coherent_periode(
    cursor, annee: int, mois_debut: int, mois_fin: int
) -> int:
    """Insère un modèle mensuel type (mois=0) et le budget mensuel sur [mois_debut..mois_fin]."""
    budget_mensuel = [
        ("produits_encaissables", "70110", 3200.00),  # Traitement / Salaire
        ("charges_decaissables", "60641", 450.00),    # Courses alimentaires
        ("charges_decaissables", "64210", 120.00),    # Carburant
        ("charges_decaissables", "62630", 40.00),     # Internet
        ("charges_decaissables", "61620", 95.00),     # Mutuelle santé
        ("charges_decaissables", "64321", 80.00),     # Restaurant
        ("charges_decaissables", "66110", 120.00),    # Intérêts emprunt
        ("charges_decaissables", "66120", 30.00),     # Assurance emprunt
        ("remb_emprunts", "16412", 650.00),           # Remboursement capital emprunt
        ("achats_immo_fin", "27110", 300.00),         # Épargne de précaution
    ]
    nb_lignes = 0
    for mois in [0] + list(range(mois_debut, mois_fin + 1)):
        for id_rubrique, compte, montant in budget_mensuel:
            cursor.execute(
                """
                INSERT OR REPLACE INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant)
                VALUES (?, ?, ?, ?, ?);
                """,
                (annee, mois, id_rubrique, compte, montant),
            )
            nb_lignes += 1
    return nb_lignes


def _generer_releve_et_rapprochements(
    cursor,
    id_compte_banque: int,
    annee: int,
    mois_debut: int,
    mois_fin: int,
    mouvements_banque: list[dict],
    id_mvt_ouverture_bnq: int | None = None,
    solde_initial_bnq: Decimal | float = Decimal("3500.00"),
    iban: str = "FR7630004000010001234567830",
) -> tuple[int, int, int]:
    """Crée un relevé bancaire de test correspondant aux écritures 51210 et rapproche tout sauf les 2 dernières."""
    if not mouvements_banque:
        return 0, 0, 0

    date_debut = mouvements_banque[0]["date_op"]
    date_fin = mouvements_banque[-1]["date_op"]
    solde_init_dec = arrondir_decimal(solde_initial_bnq)
    solde_fin = solde_init_dec + sum(
        (arrondir_decimal(m["montant"]) for m in mouvements_banque), Decimal("0.00")
    )

    nom_fichier = f"releve_test_{annee}_M{mois_debut:02d}-M{mois_fin:02d}.ofx"
    horodatage = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    nb_total_insert = len(mouvements_banque) + (1 if id_mvt_ouverture_bnq else 0)
    cursor.execute(
        """
        INSERT INTO releves_imports
        (id_compte_banque, nom_fichier, date_import, date_debut_releve, date_fin_releve,
         solde_releve_fin, nb_lignes_total, nb_lignes_importees, nb_doublons_ignores)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0);
        """,
        (
            id_compte_banque,
            nom_fichier,
            horodatage,
            date_debut,
            date_fin,
            to_float(solde_fin),
            nb_total_insert,
            nb_total_insert,
        ),
    )
    id_import = cursor.lastrowid

    nb_lignes = len(mouvements_banque)
    # Laisser les 2 dernières opérations non rapprochées pour tester le rapprochement !
    nb_a_rapprocher = max(0, nb_lignes - 2)
    nb_rapprochees = 0

    # Pointer l'écriture d'À-nouveau au 01/01 via une ligne manuelle A_NOUVEAU
    # pour que la concordance bilatérale démarre exactement à 0.00 € (CONFORME).
    if id_mvt_ouverture_bnq is not None:
        fitid_an = f"TEST_{annee}_AN_0000"
        hash_an = hashlib.sha256(f"{iban}|{fitid_an}".encode("utf-8")).hexdigest()
        cursor.execute(
            """
            INSERT INTO releves_lignes
            (id_import, id_compte_banque, fitid, hash_unique, date_operation, annee,
             montant, type_op, checknum, libelle, memo, est_rapproche, code_rapprochement,
             est_ecarte, est_manuel)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'A_NOUVEAU', '', ?, 'À-nouveau initial test COMDE', 1, 'R0000', 0, 1);
            """,
            (
                id_import,
                id_compte_banque,
                fitid_an,
                hash_an,
                _date_fr(annee, 1, 1),
                annee,
                to_float(solde_init_dec),
                f"À-nouveau / Solde initial {annee}",
            ),
        )
        id_rel_an = cursor.lastrowid
        cursor.execute(
            "UPDATE mouvements SET est_rapproche = 1 WHERE id_mouvement = ?;",
            (id_mvt_ouverture_bnq,),
        )
        cursor.execute(
            """
            INSERT INTO rapprochements_banque
            (code_rapprochement, id_releve_ligne, id_mouvement, type_rapprochement,
             ecart_force, commentaire, date_rapprochement)
            VALUES ('R0000', ?, ?, 'AUTO', 0.0, 'Initialisation À-nouveau base de test', ?);
            """,
            (id_rel_an, id_mvt_ouverture_bnq, horodatage),
        )
        nb_lignes += 1
        nb_rapprochees += 1

    for idx, m in enumerate(mouvements_banque):
        fitid = f"TEST_{annee}_{mois_debut:02d}_{mois_fin:02d}_{idx + 1:04d}"
        hash_u = hashlib.sha256(f"{iban}|{fitid}".encode("utf-8")).hexdigest()
        est_rappro = 1 if idx < nb_a_rapprocher else 0
        code_rappro = f"R{idx + 1:04d}" if est_rappro else None

        cursor.execute(
            """
            INSERT INTO releves_lignes
            (id_import, id_compte_banque, fitid, hash_unique, date_operation, annee,
             montant, type_op, checknum, libelle, memo, est_rapproche, code_rapprochement,
             est_ecarte, est_manuel)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'Relevé test COMDE', ?, ?, 0, 0);
            """,
            (
                id_import,
                id_compte_banque,
                fitid,
                hash_u,
                m["date_op"],
                annee,
                to_float(m["montant"]),
                "CREDIT" if m["montant"] >= 0 else "DEBIT",
                m["libelle_banque"],
                est_rappro,
                code_rappro,
            ),
        )
        id_rel = cursor.lastrowid

        if est_rappro:
            cursor.execute(
                """
                UPDATE mouvements
                SET est_rapproche = 1
                WHERE id_mouvement = ?;
                """,
                (m["id_mouvement"],),
            )
            cursor.execute(
                """
                INSERT INTO rapprochements_banque
                (code_rapprochement, id_releve_ligne, id_mouvement, type_rapprochement,
                 ecart_force, commentaire, date_rapprochement)
                VALUES (?, ?, ?, 'AUTO', 0.0, 'Initialisation base de test', ?);
                """,
                (code_rappro, id_rel, m["id_mouvement"], horodatage),
            )
            nb_rapprochees += 1

    return id_import, nb_lignes, nb_rapprochees


def _selectionner_codes_anomalies(
    nb_erreurs: int, nb_erreurs_silencieuses: int | None = None
) -> list[str]:
    """Sélectionne les codes d'anomalies (contrôles auto vs silencieuses) sans doublon."""
    if nb_erreurs <= 0:
        return []
    if nb_erreurs_silencieuses is None:
        tous = list(CODES_ANOMALIES_CONTROLE) + list(CODES_ANOMALIES_SILENCIEUSES)
        return random.sample(tous, k=min(nb_erreurs, len(tous)))

    nb_sil = max(0, min(int(nb_erreurs_silencieuses), min(nb_erreurs, NB_ERREURS_SILENCIEUSES_MAX)))
    nb_ctrl = nb_erreurs - nb_sil
    if nb_ctrl > NB_ERREURS_CONTROLE_MAX:
        nb_ctrl = NB_ERREURS_CONTROLE_MAX
        nb_sil = min(NB_ERREURS_SILENCIEUSES_MAX, nb_erreurs - nb_ctrl)

    sel = random.sample(list(CODES_ANOMALIES_CONTROLE), k=nb_ctrl) + random.sample(
        list(CODES_ANOMALIES_SILENCIEUSES), k=nb_sil
    )
    random.shuffle(sel)
    return sel


def _injecter_anomalies_defi(
    cursor,
    annee: int,
    mois_debut: int,
    mois_fin: int,
    nb_erreurs: int,
    id_compte_banque: int,
    id_import: int,
    nb_erreurs_silencieuses: int | None = None,
    profil_perso: dict | None = None,
) -> tuple[list[dict], Decimal, int, int, bool]:
    """Injecte `nb_erreurs` anomalies variées (contrôles auto + silencieuses) dans debug_defi_anomalies."""
    if nb_erreurs <= 0:
        return [], Decimal("0.00"), 0, 0, False

    selection = _selectionner_codes_anomalies(nb_erreurs, nb_erreurs_silencieuses)
    # Placer COMPTE_ENVERS en dernier pour calculer un dépassement exact du solde caisse
    if "COMPTE_ENVERS" in selection:
        selection = [c for c in selection if c != "COMPTE_ENVERS"] + ["COMPTE_ENVERS"]

    horodatage = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    date_jour = session.obtenir_date_du_jour()
    anomalies_creees: list[dict] = []
    delta_solde_bnq = Decimal("0.00")
    nb_lignes_bnq_ajout = 0
    nb_rappro_ajout = 0
    besoin_abo_retard = False
    seq_rappro = 9000
    iban_bnq = (
        profil_perso.get("iban_banque", "FR7630004000010001234567830")
        if profil_perso
        else "FR7630004000010001234567830"
    )
    cpt_bnq = (
        profil_perso.get("compte_banque", "51210") if profil_perso else "51210"
    )

    def _rapprocher(date_op: str, montant_signe: float, lib_bq: str, id_mvt_bnq: int, tag: str) -> None:
        nonlocal delta_solde_bnq, nb_lignes_bnq_ajout, nb_rappro_ajout, seq_rappro
        seq_rappro += 1
        fitid = f"DEFI_{tag}_{annee}_{seq_rappro}"
        code_r = f"R{seq_rappro}"
        delta = _rapprocher_mvt_banque_seeder(
            cursor,
            id_import,
            id_compte_banque,
            annee,
            date_op,
            montant_signe,
            lib_bq,
            id_mvt_bnq,
            code_r,
            fitid,
            horodatage,
        )
        delta_solde_bnq += arrondir_decimal(delta)
        nb_lignes_bnq_ajout += 1
        nb_rappro_ajout += 1

    # Garantir que la caisse dispose d'un coussin si des anomalies caisse silencieuses sont tirées sans COMPTE_ENVERS
    anomalies_caisse_sil = {"ERREUR_ZERO_EN_TROP", "NOTE_ALERTE_PROVISOIRE", "AVOIR_INVERSE_CAISSE"}
    if ("COMPTE_ENVERS" not in selection) and any(c in selection for c in anomalies_caisse_sil):
        date_appro = _date_fr(annee, mois_debut, 2)
        _, ids_app = _inserer_piece(
            cursor,
            annee,
            date_appro,
            "Retrait DAB approvisionnement caisse",
            [("53010", 300.00, 0.0), ("51210", 0.0, 300.00)],
            moyen_paiement="Retrait DAB",
        )
        _rapprocher(date_appro, -300.00, "RETRAIT DAB APPRO CAISSE", ids_app["51210"][0], "APPRO")

    for code in selection:
        if code == "ABONNEMENT_EN_RETARD":
            # Sera finalisé après l'étape 10 (création des abonnements)
            besoin_abo_retard = True
            continue

        # ======================================================================
        # A. ANOMALIES DÉTECTABLES PAR LES CONTRÔLES AUTOMATIQUES (12)
        # ======================================================================
        if code == "DOUBLON_JOURNAL":
            pool = [
                ("Station Total Carburant (ticket)", "64210", 42, 78, "CB TOTAL ENERGIES"),
                ("Pharmacie du Centre", "64120", 18, 54, "CB PHARMACIE CENTRE"),
                ("Péage Autoroute A6", "64230", 14, 46, "CB APRR PEAGE"),
                ("Boulangerie Artisanale", "60649", 12, 29, "CB BOULANGERIE"),
                ("Librairie & Presse", "64341", 19, 49, "CB LIBRAIRIE"),
            ]
            lib_err, cpt_ch, m_min, m_max, lib_bq = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 4, 24)
            montant = _montant_aleatoire(m_min, m_max)
            id_op1, ids1 = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
            )
            _rapprocher(date_err, -montant, lib_bq, ids1["51210"][0], "DBL1")
            id_op2, _ = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Doublon potentiel au journal",
                "indice": f"Une dépense de {montant:.2f} € ({cpt_ch}) semble avoir été saisie deux fois à la même date.",
                "solution": f"Doublon le {date_err} : '{lib_err}' ({montant:.2f} € sur {cpt_ch}/51210, pièces id {id_op1} & {id_op2}). Supprimer le doublon non rapproché.",
                "meta": {
                    "date_op": date_err,
                    "libelle": lib_err,
                    "compte": cpt_ch,
                    "montant": montant,
                },
            }

        elif code == "COMPTE_ENVERS":
            solde_caisse = float(
                cursor.execute(
                    """
                    SELECT COALESCE(SUM(m.debit - m.credit), 0.0) AS s
                    FROM mouvements m
                    JOIN operations o ON o.id_op = m.id_op
                    WHERE o.annee = ? AND m.id_compte = '53010';
                    """,
                    (annee,),
                ).fetchone()["s"]
            )
            pool = [
                ("Achat outillage réglé par erreur en caisse", "60501"),
                ("Réparation vélo payée par erreur en espèces", "64361"),
                ("Achat vêtements imputé par erreur sur la caisse", "64510"),
                ("Achat électroménager passé à tort en porte-monnaie", "60504"),
            ]
            lib_err, cpt_ch = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 10, 25)
            montant = to_float(max(260.0, solde_caisse + random.choice([95.0, 130.0, 165.0, 210.0])))
            id_op, _ = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant, 0.0), ("53010", 0.0, montant)],
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Compte à l'envers (solde anormal)",
                "indice": "Un compte de trésorerie / caisse présente un solde créditeur anormal.",
                "solution": f"Le compte 53010 (Porte-monnaie) est négatif suite à la pièce id {id_op} du {date_err} ({montant:.2f} €).",
                "meta": {"compte": "53010", "id_op": id_op},
            }

        elif code == "TIERS_RETARD":
            pool = [
                ("Facture garagiste impayée", "64220", "40160", 95, 240),
                ("Note plombier en attente de règlement", "60503", "40160", 85, 195),
                ("Facture vétérinaire à régler", "64199", "40160", 65, 160),
                ("Facture dentiste impayée", "64110", "40160", 70, 180),
            ]
            lib_err, cpt_ch, cpt_t, m_min, m_max = random.choice(pool)
            date_op = _date_fr(annee, mois_debut, random.randint(3, 8))
            dt_ech = date_jour - timedelta(days=random.randint(10, 25))
            if dt_ech.year != annee:
                date_ech = _date_fr(annee, mois_debut, random.randint(10, 16))
            else:
                date_ech = dt_ech.strftime("%d/%m/%Y")
            montant = _montant_aleatoire(m_min, m_max)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_op,
                lib_err,
                [(cpt_ch, montant, 0.0), (cpt_t, 0.0, montant)],
                date_echeance=date_ech,
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Dette tiers en retard de paiement",
                "indice": "Consultez l'échéancier des tiers : une dette fournisseur a dépassé son échéance.",
                "solution": f"'{lib_err}' ({montant:.2f} € sur {cpt_t}, pièce id {id_op}) échue le {date_ech}.",
                "meta": {"id_mouvement": ids[cpt_t][0], "compte": cpt_t},
            }

        elif code == "TIERS_SOLDE_NON_LETTRE":
            pool = [
                ("Avance sortie entre amis", "Remboursement sortie entre amis", "64321", "40150", 45, 110),
                ("Cadeau commun avancé par un ami", "Virement remboursement cadeau commun", "64399", "40150", 35, 95),
                ("Billets concert avancés", "Remboursement billets concert", "64332", "40150", 50, 130),
            ]
            lib_f, lib_r, cpt_ch, cpt_t, m_min, m_max = random.choice(pool)
            m_cible = random.randint(mois_debut, mois_fin)
            j_f = random.randint(4, 14)
            date_f = _date_fr(annee, m_cible, j_f)
            date_r = _date_fr(annee, m_cible, j_f + random.randint(3, 7))
            montant = _montant_aleatoire(m_min, m_max, centimes=(0.0, 0.5))
            id_op_f, ids_f = _inserer_piece(
                cursor,
                annee,
                date_f,
                lib_f,
                [(cpt_ch, montant, 0.0), (cpt_t, 0.0, montant)],
                date_echeance=date_r,
            )
            id_op_r, ids_r = _inserer_piece(
                cursor,
                annee,
                date_r,
                lib_r,
                [(cpt_t, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Virement",
            )
            _rapprocher(date_r, -montant, f"VIR {lib_r.upper()[:24]}", ids_r["51210"][0], "TIERS")
            anomalie = {
                "code_anomalie": code,
                "titre": "Compte tiers soldé mais non lettré",
                "indice": "Un compte de dettes (classe 40) est à 0,00 € mais ses mouvements ne sont pas lettrés.",
                "solution": f"Compte {cpt_t} : lettrer les pièces id {id_op_f} et {id_op_r} ({montant:.2f} €).",
                "meta": {
                    "compte": cpt_t,
                    "id_mvts": [ids_f[cpt_t][0], ids_r[cpt_t][0]],
                },
            }

        elif code == "TIERS_SANS_ECHEANCE":
            pool = [
                ("Participation repas famille", "64321", "40140", 42, 96),
                ("Part location week-end famille", "64410", "40140", 65, 140),
                ("Avance courses famille", "60641", "40140", 38, 84),
            ]
            lib_err, cpt_ch, cpt_t, m_min, m_max = random.choice(pool)
            date_op = _date_aleatoire(annee, mois_debut, mois_fin, 5, 22)
            montant = _montant_aleatoire(m_min, m_max, centimes=(0.0, 0.5))
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_op,
                lib_err,
                [(cpt_ch, montant, 0.0), (cpt_t, 0.0, montant)],
                date_echeance=None,
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Mouvement tiers ouvert sans date d'échéance",
                "indice": "Une dette sur un compte tiers (40xxx) n'a aucune date d'échéance renseignée.",
                "solution": f"Compte {cpt_t}, pièce id {id_op} du {date_op} ('{lib_err}', {montant:.2f} €) sans échéance.",
                "meta": {"id_mouvement": ids[cpt_t][0], "compte": cpt_t},
            }

        elif code == "RELEVE_BANQUE_OUBLIE":
            pool = [
                ("CB LIBRAIRIE CENTRALE (OUBLI)", 19, 45),
                ("CB CINEMA UGC (OUBLI)", 18, 38),
                ("CB DECATHLON SPORT (OUBLI)", 28, 79),
                ("CB FLEURISTE DU MARCHE (OUBLI)", 22, 52),
                ("PRLV STREAMING MUSIQUE (OUBLI)", 10, 19),
            ]
            lib_bq, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 22)
            montant = -_montant_aleatoire(m_min, m_max, centimes=(0.0, 0.5, 0.9))
            fitid = f"DEFI_OUBLI_{annee}_{mois_debut:02d}_{random.randint(100, 999)}"
            hash_u = hashlib.sha256(
                f"FR7630004000010001234567830|{fitid}".encode("utf-8")
            ).hexdigest()
            cursor.execute(
                """
                INSERT INTO releves_lignes
                (id_import, id_compte_banque, fitid, hash_unique, date_operation, annee,
                 montant, type_op, checknum, libelle, memo, est_rapproche, code_rapprochement,
                 est_ecarte, est_manuel)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'DEBIT', '', ?, 'Ligne non comptabilisée', 0, NULL, 0, 0);
                """,
                (id_import, id_compte_banque, fitid, hash_u, date_err, annee, montant, lib_bq),
            )
            id_rel = cursor.lastrowid
            cursor.execute(
                """
                UPDATE releves_imports
                SET solde_releve_fin = ROUND(solde_releve_fin + ?, 2),
                    nb_lignes_total = nb_lignes_total + 1,
                    nb_lignes_importees = nb_lignes_importees + 1
                WHERE id_import = ?;
                """,
                (montant, id_import),
            )
            delta_solde_bnq += arrondir_decimal(montant)
            nb_lignes_bnq_ajout += 1
            anomalie = {
                "code_anomalie": code,
                "titre": "Opération bancaire oubliée en comptabilité",
                "indice": "Le relevé bancaire contient une dépense absente du journal comptable.",
                "solution": f"Relevé BNP du {date_err} : '{lib_bq}' ({montant:.2f} €, id relevé {id_rel}) à comptabiliser et rapprocher.",
                "meta": {"id_releve_ligne": id_rel, "date_op": date_err, "montant": montant},
            }

        elif code == "COMPTE_ATTENTE_471":
            _assurer_compte_existe(cursor, annee, "47100", "Compte d'attente", "4", 4, "D")
            pool = [
                ("Prélèvement inconnu à ventiler", 34, 89),
                ("Dépense CB sans justificatif (à affecter)", 25, 74),
                ("Achat en ligne en attente de facture", 40, 115),
            ]
            lib_err, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 22)
            montant = _montant_aleatoire(m_min, m_max)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [("47100", montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
            )
            _rapprocher(date_err, -montant, "CB A VENTILER 47100", ids["51210"][0], "471")
            anomalie = {
                "code_anomalie": code,
                "titre": "Compte d'attente 47100 non soldé",
                "indice": "Une opération a été mise temporairement en compte d'attente (471xx) et n'a pas été reclassée.",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} €) : reclasser 47100 sur un compte de charge.",
                "meta": {"compte": "47100", "id_op": id_op},
            }

        elif code == "VIREMENT_INTERNE_580":
            _assurer_compte_existe(cursor, annee, "58000", "Virements internes", "5", 5, "D")
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 22)
            montant = _montant_aleatoire(100, 350, centimes=(0.0,))
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                "Virement interne vers livret (moitié manquante)",
                [("58000", montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Virement",
            )
            _rapprocher(date_err, -montant, "VIR INTERNE 58000", ids["51210"][0], "580")
            anomalie = {
                "code_anomalie": code,
                "titre": "Compte de virements internes 58000 non soldé",
                "indice": "Un virement interne (580xx) n'a été comptabilisé que d'un seul côté.",
                "solution": f"Compte 58000 bloqué à {montant:.2f} € (pièce id {id_op} du {date_err}) : solder 58000 vers le compte destinataire (ex. 27110 ou 53010).",
                "meta": {"compte": "58000", "id_op": id_op},
            }

        elif code == "SUSPENS_BANCAIRE_ANCIEN":
            pool = [
                ("Chèque association sportive (jamais encaissé ?)", "64361", 45, 120, "Chèque"),
                ("Cotisation club photo saisie sur banque au lieu d'espèces", "64362", 35, 90, "Carte bancaire"),
                ("Réparation vélo saisie en banque mais payée en espèces", "64399", 28, 75, "Carte bancaire"),
            ]
            lib_err, cpt_ch, m_min, m_max, mp = random.choice(pool)
            date_err = _date_fr(annee, mois_debut, random.randint(2, 10))
            montant = _montant_aleatoire(m_min, m_max)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement=mp,
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Suspens bancaire ancien non rapproché",
                "indice": "Une écriture ancienne sur le compte bancaire 51210 n'a jamais été rapprochée avec le relevé.",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} € sur 51210) : vérifier et corriger le compte (ex. 53010) ou supprimer/rapprocher.",
                "meta": {"id_mouvement": ids["51210"][0], "id_op": id_op},
            }

        elif code == "PIECE_SANS_LIBELLE":
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 24)
            montant = _montant_aleatoire(15, 65)
            cpt_ch = random.choice(["60641", "64210", "64321", "64120"])
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                "",
                [(cpt_ch, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
            )
            _rapprocher(date_err, -montant, "CB SANS LIBELLE", ids["51210"][0], "NOLIB")
            anomalie = {
                "code_anomalie": code,
                "titre": "Pièce comptable sans libellé",
                "indice": "Une écriture du journal a été enregistrée avec un libellé vide (contrôle d'intégrité).",
                "solution": f"Pièce id {id_op} du {date_err} ({montant:.2f} € sur {cpt_ch}) : renseigner un libellé explicite au Journal.",
                "meta": {"id_op": id_op},
            }

        elif code == "IMMO_SANS_FICHE":
            pool = [
                ("Achat lave-linge Bosch (sans fiche immo)", "21850", 520, 890),
                ("Achat bureau bois massif (sans fiche immo)", "21840", 480, 790),
                ("Achat perceuse professionnelle (sans fiche immo)", "21500", 350, 620),
            ]
            lib_err, cpt_immo, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 22)
            montant = _montant_aleatoire(m_min, m_max, centimes=(0.0,))
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_immo, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
            )
            _rapprocher(date_err, -montant, f"CB {lib_err.upper()[:22]}", ids["51210"][0], "IMMO")
            anomalie = {
                "code_anomalie": code,
                "titre": "Immobilisation comptabilisée sans fiche",
                "indice": "Un compte d'immobilisation (21xxx) a été débité mais aucune fiche d'immobilisation correspondante n'existe.",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} € sur {cpt_immo}) : créer la fiche dans Immobilisations (Menu 1.4) ou reclasser en charge.",
                "meta": {"id_op": id_op, "compte": cpt_immo, "montant": montant},
            }

        # ======================================================================
        # B. ANOMALIES SILENCIEUSES — AUDIT ANALYTIQUE (12)
        # ======================================================================
        elif code == "FAUX_A_NOUVEAU":
            pool = [
                ("Courses supermarché (marqué AN à tort)", "60641", 65, 135),
                ("Plein carburant (marqué AN à tort)", "64210", 52, 88),
                ("Restaurant du midi (marqué AN à tort)", "64321", 28, 64),
            ]
            lib_err, cpt_ch, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 6, 24)
            montant = _montant_aleatoire(m_min, m_max)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant, 0.0), ("51210", 0.0, montant)],
                type_op="OUVERTURE",
                moyen_paiement="Carte bancaire",
            )
            _rapprocher(date_err, -montant, "CB FAUX AN", ids["51210"][0], "FAN")
            anomalie = {
                "code_anomalie": code,
                "titre": "Écriture courante marquée [AN] à tort",
                "indice": "Le Tableau de financement compte plus d'une pièce d'ouverture [AN] : une dépense ordinaire a le mauvais type.",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} €) : utiliser [O] au Journal pour la repasser en COURANTE.",
                "meta": {"id_op": id_op},
            }

        elif code == "IMPUTATION_ERRONEE":
            pool = [
                ("Facture Électricité EDF", "64321", "60101", 95, 185, "Restauration au lieu d'Électricité"),
                ("Courses alimentaires Carrefour", "64220", "60641", 85, 165, "Réparation voiture au lieu d'Alimentaire"),
                ("Cotisation Mutuelle Santé", "64331", "64199", 72, 135, "Cinéma/Loisirs au lieu de Santé"),
                ("Plein essence Autoroute", "60102", "64210", 58, 92, "Eau au lieu de Carburant"),
            ]
            lib_err, mauvais_cpt, bon_cpt, m_min, m_max, explication = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 4, 24)
            montant = _montant_aleatoire(m_min, m_max)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(mauvais_cpt, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
            )
            _rapprocher(date_err, -montant, f"CB {lib_err.upper()[:22]}", ids["51210"][0], "IMP")
            anomalie = {
                "code_anomalie": code,
                "titre": "Erreur d'imputation de compte de charge",
                "indice": f"Une dépense évidente est classée sur un mauvais poste budgétaire ({explication}).",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} €) imputée en {mauvais_cpt} au lieu de {bon_cpt}.",
                "meta": {"id_op": id_op, "mauvais_compte": mauvais_cpt, "bon_compte": bon_cpt},
            }

        elif code == "ERREUR_ZERO_EN_TROP":
            pool = [
                ("Boulangerie du coin (espèces)", "60649", 6.5, 14.5),
                ("Café & croissants (espèces)", "64322", 5.5, 12.0),
                ("Presse / Journal (espèces)", "64313", 4.5, 9.5),
            ]
            lib_err, cpt_ch, v_min, v_max = random.choice(pool)
            vrai_montant = to_float(round(random.uniform(v_min, v_max) * 2) / 2)
            montant_errone = to_float(vrai_montant * 10)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 24)
            id_op, _ = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant_errone, 0.0), ("53010", 0.0, montant_errone)],
                commentaire=f"Ticket papier : {vrai_montant:.2f} EUR",
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Erreur de saisie (zéro en trop en caisse)",
                "indice": "Une petite dépense en espèces présente un montant 10 fois trop élevé par rapport à son ticket (voir Grand Livre 53010).",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}') saisie à {montant_errone:.2f} € au lieu de {vrai_montant:.2f} €.",
                "meta": {"id_op": id_op, "montant_errone": montant_errone, "vrai_montant": vrai_montant},
            }

        elif code == "MOYEN_PAIEMENT_MANQUANT":
            pool = [
                ("Achat pharmacie (moyen paiement oublié)", "64120", 24, 58),
                ("Sortie cinéma (moyen paiement oublié)", "64331", 18, 42),
                ("Achat livres (moyen paiement oublié)", "64341", 22, 55),
            ]
            lib_err, cpt_ch, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 24)
            montant = _montant_aleatoire(m_min, m_max)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement=None,
            )
            _rapprocher(date_err, -montant, "CB MOYEN OUBLIE", ids["51210"][0], "MPM")
            anomalie = {
                "code_anomalie": code,
                "titre": "Moyen de paiement manquant sur opération bancaire",
                "indice": "Une écriture sur le compte bancaire 51210 n'a aucun moyen de paiement renseigné.",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} €) : éditer la pièce pour renseigner le moyen de paiement.",
                "meta": {"id_mouvement": ids["51210"][0], "id_op": id_op},
            }

        elif code == "EMPRUNT_NON_VENTILE":
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 12)
            montant = random.choice([450.0, 520.0, 610.0, 680.0])
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                "Échéance prêt travaux (non ventilée capital/intérêts)",
                [("66110", montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Prélèvement",
            )
            _rapprocher(date_err, -montant, "PRLV PRET TRAVAUX", ids["51210"][0], "EMP")
            anomalie = {
                "code_anomalie": code,
                "titre": "Mensualité d'emprunt non ventilée (100 % en intérêts)",
                "indice": "Une échéance d'emprunt a été passée intégralement en intérêts (66110) sans amortir le capital (164xx).",
                "solution": f"Pièce id {id_op} du {date_err} ({montant:.2f} €) : ventiler une part de capital sur 16412 (ou 16411) et les intérêts sur 66110.",
                "meta": {"id_op": id_op},
            }

        elif code == "EPARGNE_EN_CHARGE":
            pool = [
                ("Virement Épargne de précaution (passé en charge)", "64399", 150, 350),
                ("Versement livret épargne travaux (passé en charge)", "60503", 200, 400),
            ]
            lib_err, mauvais_cpt, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 10, 25)
            montant = _montant_aleatoire(m_min, m_max, centimes=(0.0,))
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(mauvais_cpt, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Virement",
            )
            _rapprocher(date_err, -montant, "VIR EPARGNE PRECAUTION", ids["51210"][0], "EPG")
            anomalie = {
                "code_anomalie": code,
                "titre": "Virement d'épargne passé en charge",
                "indice": "Un transfert vers l'épargne durable a été imputé en charge (6xxxx) au lieu d'un compte 271xx (fausse la CAF et l'épargne).",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} €) : reclasser {mauvais_cpt} vers 27110.",
                "meta": {"id_op": id_op, "mauvais_compte": mauvais_cpt},
            }

        elif code == "NOTE_ALERTE_PROVISOIRE":
            pool = [
                ("Achat fournitures (montant provisoire)", "60501", 32, 58),
                ("Repas midi (note à vérifier)", "64321", 24, 48),
                ("Fleurs marché (montant estimé)", "64399", 20, 42),
            ]
            lib_err, cpt_ch, m_min, m_max = random.choice(pool)
            montant_prov = _montant_aleatoire(m_min, m_max, centimes=(0.0,))
            vrai_montant = to_float(montant_prov - random.choice([4.20, 6.50, 7.80]))
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 24)
            id_op, _ = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant_prov, 0.0), ("53010", 0.0, montant_prov)],
                commentaire=f"À VÉRIFIER : montant provisoire, ticket réel {vrai_montant:.2f} €",
                commentaire_important=1,
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Écriture avec note d'alerte [!] non traitée",
                "indice": "Une pièce en caisse porte un commentaire important [!] en jaune signalant un montant provisoire à corriger.",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}') : ajuster {montant_prov:.2f} € -> {vrai_montant:.2f} € et lever l'alerte [!].",
                "meta": {"id_op": id_op, "montant_provisoire": montant_prov},
            }

        elif code == "RETRAIT_DAB_EN_CHARGE":
            pool = [
                ("Retrait DAB Distributeur espèces", "60649", 60, 140),
                ("Retrait espèces Guichet BNP", "64399", 50, 120),
            ]
            lib_err, mauvais_cpt, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 24)
            montant = float(random.randrange(m_min, m_max + 1, 20))
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(mauvais_cpt, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Retrait DAB",
            )
            _rapprocher(date_err, -montant, "RETRAIT DAB ESPECES", ids["51210"][0], "DAB")
            anomalie = {
                "code_anomalie": code,
                "titre": "Retrait DAB passé en charge au lieu de Caisse",
                "indice": "Un retrait d'espèces au distributeur a été imputé en charge (6xxxx) au lieu d'alimenter le porte-monnaie (53010).",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} €) : remplacer {mauvais_cpt} par 53010.",
                "meta": {"id_op": id_op, "mauvais_compte": mauvais_cpt},
            }

        elif code == "IMMO_PASSEE_EN_CHARGE":
            pool = [
                ("Achat ordinateur portable MacBook", "60501", "21830", 1150, 1490),
                ("Achat vélo électrique urbain", "64361", "21820", 1200, 1650),
                ("Achat réfrigérateur américain", "60504", "21850", 780, 1180),
            ]
            lib_err, mauvais_cpt, bon_cpt, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 22)
            montant = _montant_aleatoire(m_min, m_max, centimes=(0.0,))
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(mauvais_cpt, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
            )
            _rapprocher(date_err, -montant, f"CB {lib_err.upper()[:22]}", ids["51210"][0], "IMC")
            anomalie = {
                "code_anomalie": code,
                "titre": "Achat d'immobilisation passé en charge",
                "indice": "Un équipement durable coûteux (> 700 €) a été passé en charge courante (6xxxx) au lieu d'être immobilisé (21xxx).",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} €) : reclasser {mauvais_cpt} vers {bon_cpt} (et créer la fiche immo).",
                "meta": {"id_op": id_op, "mauvais_compte": mauvais_cpt, "bon_compte": bon_cpt},
            }

        elif code == "INTERETS_EN_CAPITAL":
            pool = [
                ("Intérêts annuels livret épargne", 32, 95),
                ("Intérêts créditeurs compte épargne", 24, 78),
            ]
            lib_err, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 3, 18)
            montant = _montant_aleatoire(m_min, m_max)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [("51210", montant, 0.0), ("10100", 0.0, montant)],
                moyen_paiement="Virement",
            )
            _rapprocher(date_err, montant, "INTERETS CREDITEURS", ids["51210"][0], "INT")
            anomalie = {
                "code_anomalie": code,
                "titre": "Intérêts d'épargne imputés en Capital (10100)",
                "indice": "Le Tableau de financement affiche une fausse 'Augmentation de capital en numéraire' : des intérêts ont été mis en 10100.",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', +{montant:.2f} €) : reclasser 10100 vers 76100 (Produits financiers).",
                "meta": {"id_op": id_op, "mauvais_compte": "10100"},
            }

        elif code == "AVOIR_INVERSE_CAISSE":
            pool = [
                ("Remboursement retour chaussures (espèces)", "64520", 22, 48),
                ("Avoir retour magasin vêtements (espèces)", "64510", 18, 42),
                ("Remboursement article défectueux (espèces)", "60501", 16, 38),
            ]
            lib_err, cpt_ch, m_min, m_max = random.choice(pool)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 5, 24)
            montant = _montant_aleatoire(m_min, m_max)
            # Saisi à l'envers : Débit charge / Crédit caisse au lieu de Débit caisse / Crédit charge
            id_op, _ = _inserer_piece(
                cursor,
                annee,
                date_err,
                lib_err,
                [(cpt_ch, montant, 0.0), ("53010", 0.0, montant)],
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Avoir / remboursement espèces saisi à l'envers",
                "indice": "Un remboursement reçu en espèces a été enregistré comme une dépense (Crédit 53010 au lieu de Débit 53010).",
                "solution": f"Pièce id {id_op} du {date_err} ('{lib_err}', {montant:.2f} €) : inverser Débit/Crédit (53010 au Débit, {cpt_ch} au Crédit).",
                "meta": {"id_op": id_op},
            }

        elif code == "DOUBLON_REF_FACTURE":
            ref_fac = f"FAC-{annee}-{random.randint(1040, 8990)}"
            pool = [
                ("Facture entretien jardin", "Règlement paysagiste", "60503", 68, 145),
                ("Facture optique lunettes", "Solde opticien centre", "64130", 85, 190),
                ("Facture réparation électroménager", "Intervention dépanneur", "60504", 55, 130),
            ]
            lib1, lib2, cpt_ch, m_min, m_max = random.choice(pool)
            montant = _montant_aleatoire(m_min, m_max)
            d1 = _date_fr(annee, mois_debut, random.randint(2, 6))
            d2 = _date_fr(annee, mois_fin, random.randint(20, 26))
            id_op1, ids1 = _inserer_piece(
                cursor,
                annee,
                d1,
                lib1,
                [(cpt_ch, montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
                commentaire=f"Réf. {ref_fac}",
            )
            _rapprocher(d1, -montant, f"CB {lib1.upper()[:22]}", ids1["51210"][0], "DRF1")
            id_op2, _ = _inserer_piece(
                cursor,
                annee,
                d2,
                lib2,
                [(cpt_ch, montant, 0.0), ("53010", 0.0, montant)],
                commentaire=f"Réf. {ref_fac} (saisie en double ?)",
            )
            anomalie = {
                "code_anomalie": code,
                "titre": "Doublon déguisé (même référence de facture)",
                "indice": f"Deux dépenses à dates éloignées et libellés différents portent la même référence de facture ({ref_fac}) pour {montant:.2f} €.",
                "solution": f"Référence {ref_fac} ({montant:.2f} € sur {cpt_ch}) saisie deux fois : pièce id {id_op1} ({d1}) et pièce id {id_op2} ({d2}). Supprimer le doublon.",
                "meta": {"id_op1": id_op1, "id_op2": id_op2, "ref": ref_fac},
            }

        elif code == "TIERS_IMPUTATION_ATYPIQUE":
            # Carrefour a déjà ses écritures habituelles sur 60641 (Alimentaire) -> imputation isolée erronée sur 64321 (Loisirs)
            d_err = _date_aleatoire(annee, mois_debut, mois_fin, 8, 22)
            montant = _montant_aleatoire(38, 86)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                d_err,
                "Achat supermarché Carrefour",
                [("64321", montant, 0.0), ("51210", 0.0, montant)],
                moyen_paiement="Carte bancaire",
                tiers_nom="Carrefour",
            )
            _rapprocher(d_err, -montant, "CB CARREFOUR COURSES", ids["51210"][0], "TIA")
            anomalie = {
                "code_anomalie": code,
                "titre": "Imputation atypique d'un tiers (Carrefour sur 64321)",
                "indice": "Le Tableau de bord (contrôle imputations_tiers_atypiques) et l'écran 1.3.3 signalent un tiers imputé isolément sur un mauvais compte.",
                "solution": f"Pièce id {id_op} du {d_err} ({montant:.2f} €) : Carrefour est imputé sur 64321 au lieu de 60641 (Alimentaire). Corriger le compte.",
                "meta": {
                    "id_op": id_op,
                    "id_mouvement": ids["64321"][0],
                    "compte_errone": "64321",
                    "tiers_nom": "Carrefour",
                },
            }

        elif code == "TIERS_DOUBLON_ORTHOGRAPHE":
            # Quasi-doublon orthographique (« INTERMARCH » en mode perso ou « CARREFOR » en mode anonyme)
            d_err = _date_aleatoire(annee, mois_debut, mois_fin, 7, 23)
            montant = _montant_aleatoire(32, 74)
            nom_cible = "Carrefour"
            nom_dup = "CARREFOR"
            if profil_perso:
                for cand in ("INTERMARCHE", "BOULANGERIE", "WELDOM"):
                    if any(
                        p.upper() == cand
                        for p in profil_perso.get("partenaires_frequents", [])
                    ):
                        nom_cible = cand
                        nom_dup = cand[:-1]
                        break
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                d_err,
                f"Courses alimentaires {nom_cible}",
                [("60641", montant, 0.0), (cpt_bnq, 0.0, montant)],
                moyen_paiement="Carte bancaire",
                tiers_nom=nom_dup,
            )
            _rapprocher(d_err, -montant, f"CB {nom_cible.upper()}", ids[cpt_bnq][0], "TDO")
            id_part_dup = _obtenir_ou_creer_partenaire_seeder(cursor, nom_dup)
            anomalie = {
                "code_anomalie": code,
                "titre": f"Doublon orthographique de tiers ({nom_dup} vs {nom_cible})",
                "indice": "Un tiers comporte une faute de frappe dans le référentiel : utilisez [D] Doublons dans le Menu 1.3.3 pour le détecter et le fusionner.",
                "solution": f"Dans Menu 1.3.3 ([D] Doublons), fusionner « {nom_dup} » (pièce id {id_op} du {d_err}) dans « {nom_cible} ».",
                "meta": {
                    "id_op": id_op,
                    "id_partenaire_doublon": id_part_dup,
                    "nom_doublon": nom_dup,
                },
            }

        elif code == "ENVELOPPE_NON_RAPATRIEE":
            # Grosse dépense couverte par une enveloppe livret (51720 Vacances ou 51710 Voiture)
            # payée depuis le compte courant sans le virement retour depuis le livret.
            d_err = _date_aleatoire(annee, mois_debut, mois_fin, 6, 22)
            montant = _montant_aleatoire(320, 540, centimes=(0.0, 0.5))
            cpt_env = "51720"
            cpt_chg = "64410"
            lib_env = "Vacances"
            lib_dep = "Réservation gîte séjour vacances (enveloppe non rapatriée)"
            part_dep = "Gîtes de France"
            _assurer_compte_existe(cursor, annee, cpt_env, "Epargne – Vacances", "517", 5, "D")
            _assurer_compte_existe(cursor, annee, cpt_chg, "Hébergement", "644", 6, "D")
            row_av = cursor.execute(
                """
                SELECT COALESCE(SUM(m.credit), 0.0) AS tot_c
                FROM mouvements m
                JOIN operations o ON o.id_op = m.id_op
                WHERE o.annee = ? AND TRIM(m.id_compte) = ?;
                """,
                (annee, cpt_env),
            ).fetchone()
            credit_avant = float(row_av["tot_c"] or 0.0)
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                d_err,
                lib_dep,
                [(cpt_chg, montant, 0.0), (cpt_bnq, 0.0, montant)],
                moyen_paiement="Carte bancaire",
                tiers_nom=part_dep,
            )
            _rapprocher(d_err, -montant, "CB RESERVATION VACANCES", ids[cpt_bnq][0], "ENV")
            anomalie = {
                "code_anomalie": code,
                "titre": f"Enveloppe livret {cpt_env} ({lib_env}) non rapatriée",
                "indice": "Le Tableau de bord (rapatriement_enveloppes_livret) ou le Menu 1.1.3 (ENV) signale un transfert livret → compte courant en attente.",
                "solution": f"Dépense {cpt_chg} de {montant:.2f} € (pièce id {id_op} du {d_err}) non couverte : rapatrier {montant:.2f} € depuis {cpt_env} vers {cpt_bnq} (Menu 1.1.3).",
                "meta": {
                    "id_op": id_op,
                    "compte_enveloppe": cpt_env,
                    "montant": montant,
                    "credit_avant": credit_avant,
                },
            }

        elif code == "PETIT_ECART_BANCAIRE_OFX":
            # Petit achat réel (péage SANEF ou boulangerie) présent sur le relevé OFX mais oublié au journal
            pool_ec = [
                ("CB SANEF PEAGE AUTOROUTE", 8, 22),
                ("CB BOULANGERIE DU CENTRE", 3, 9),
                ("CB PARKING CENTRE VILLE", 4, 12),
            ]
            lib_bq, m_min, m_max = random.choice(pool_ec)
            date_err = _date_aleatoire(annee, mois_debut, mois_fin, 4, 24)
            montant = -_montant_aleatoire(m_min, m_max, centimes=(0.1, 0.4, 0.6, 0.8))
            fitid = f"DEFI_ECART_OFX_{annee}_{mois_debut:02d}_{random.randint(100, 999)}"
            hash_u = hashlib.sha256(f"{iban_bnq}|{fitid}".encode("utf-8")).hexdigest()
            cursor.execute(
                """
                INSERT INTO releves_lignes
                (id_import, id_compte_banque, fitid, hash_unique, date_operation, annee,
                 montant, type_op, checknum, libelle, memo, est_rapproche, code_rapprochement,
                 est_ecarte, est_manuel)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'DEBIT', '', ?, 'Petit écart non saisi au journal', 0, NULL, 0, 0);
                """,
                (id_import, id_compte_banque, fitid, hash_u, date_err, annee, montant, lib_bq),
            )
            id_rel = cursor.lastrowid
            cursor.execute(
                """
                UPDATE releves_imports
                SET solde_releve_fin = ROUND(solde_releve_fin + ?, 2),
                    nb_lignes_total = nb_lignes_total + 1,
                    nb_lignes_importees = nb_lignes_importees + 1
                WHERE id_import = ?;
                """,
                (montant, id_import),
            )
            delta_solde_bnq += arrondir_decimal(montant)
            nb_lignes_bnq_ajout += 1
            anomalie = {
                "code_anomalie": code,
                "titre": "Petit écart bancaire oublié (péage / achat courant OFX)",
                "indice": "Le rapprochement bancaire (Menu 1.1.2) contient un petit débit bancaire non passé au journal.",
                "solution": f"Relevé du {date_err} : '{lib_bq}' ({montant:.2f} €, id relevé {id_rel}) à comptabiliser et rapprocher.",
                "meta": {"id_releve_ligne": id_rel, "date_op": date_err, "montant": montant},
            }

        elif code == "SANTE_NON_LETTREE":
            # Créance Sécurité Sociale (43100) + remboursement encaissé directement en 74110
            # au lieu de solder la créance 43100 (double produit + créance ouverte en retard).
            _assurer_compte_existe(cursor, annee, "43100", "Créances – Sécurité Sociale", "43", 4, "D")
            _assurer_compte_existe(cursor, annee, "74110", "Remboursement Medecin", "74", 7, "C")
            d_cre = _date_fr(annee, mois_debut, 11)
            d_remb = _date_fr(annee, mois_debut, 18)
            dt_ech_sante = date_jour - timedelta(days=10)
            d_ech = (
                dt_ech_sante.strftime("%d/%m/%Y")
                if dt_ech_sante.year == annee
                else _date_fr(annee, mois_debut, 15)
            )
            montant = _montant_aleatoire(38, 86, centimes=(0.0, 0.5))
            id_op_cre, ids_cre = _inserer_piece(
                cursor,
                annee,
                d_cre,
                "Remboursement Sécurité Sociale attendu (consultation)",
                [("43100", montant, 0.0), ("74110", 0.0, montant)],
                date_echeance=d_ech,
                tiers_nom="CPAM",
            )
            id_op_remb, ids_remb = _inserer_piece(
                cursor,
                annee,
                d_remb,
                "Virement CPAM remboursement consultation",
                [(cpt_bnq, montant, 0.0), ("74110", 0.0, montant)],
                moyen_paiement="Virement",
                tiers_nom="CPAM",
            )
            _rapprocher(d_remb, montant, "VIR CPAM REMBOURSEMENT", ids_remb[cpt_bnq][0], "SNT")
            anomalie = {
                "code_anomalie": code,
                "titre": "Remboursement santé comptabilisé en double (43100 non soldé)",
                "indice": "Une créance Sécurité Sociale (43100) reste ouverte alors que le virement CPAM a déjà été encaissé directement en 74110.",
                "solution": f"Pièce id {id_op_remb} du {d_remb} ({montant:.2f} €) : remplacer 74110 par 43100 et lettrer avec la pièce id {id_op_cre} du {d_cre}.",
                "meta": {
                    "id_op_creance": id_op_cre,
                    "id_op_remb": id_op_remb,
                    "id_mouvement_creance": ids_cre["43100"][0],
                    "compte": "43100",
                },
            }

        elif code == "PAIE_MAL_VENTILEE":
            # Silencieuse : paie mensuelle saisie en net uniquement (51210 / 70110) sans ventiler
            # Prévoyance (61610), Mutuelle (61620) et PAS (63510).
            d_err = _date_aleatoire(annee, mois_debut, mois_fin, 24, 27)
            montant_net = 3315.50 if profil_perso else 2950.00
            _assurer_compte_existe(cursor, annee, "70110", "Traitement Avant PREV MUT et PAS", "70", 7, "C")
            _assurer_compte_existe(cursor, annee, "63510", "Impot sur le revenue", "63", 6, "D")
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                d_err,
                "Paie mensuelle (saisie nette bancaire — PAS/mutuelle non ventilés)",
                [(cpt_bnq, montant_net, 0.0), ("70110", 0.0, montant_net)],
                moyen_paiement="Virement",
                tiers_nom="Employeur",
            )
            _rapprocher(d_err, montant_net, "VIR PAIE MENSUELLE NET", ids[cpt_bnq][0], "PAI")
            anomalie = {
                "code_anomalie": code,
                "titre": "Fiche de paie saisie en net sans ventilation (PAS / Prévoyance / Mutuelle)",
                "indice": "Une paie mensuelle ne comporte que 2 lignes (51210 / 70110) sans la part prélèvement à la source (63510), prévoyance (61610) ni mutuelle (61620).",
                "solution": f"Pièce id {id_op} du {d_err} ({montant_net:.2f} €) : ventiler la paie avec 63510 (PAS), 61610 (Prévoyance) et 61620 (Mutuelle) contre le brut en 70110.",
                "meta": {"id_op": id_op, "montant_net": montant_net},
            }

        else:  # EMPRUNT_ASSURANCE_OUBLIEE
            # Silencieuse : mensualité emprunt immobilier BNP ventilée en capital + intérêts
            # uniquement, en oubliant la part assurance emprunteur (66120).
            d_err = _date_aleatoire(annee, mois_debut, mois_fin, 4, 8)
            _assurer_compte_existe(cursor, annee, "16412", "Emprunt immobilier BNP", "16", 1, "C")
            _assurer_compte_existe(cursor, annee, "66110", "Remboursements intérêt sur emprunt", "66", 6, "D")
            _assurer_compte_existe(cursor, annee, "66120", "Remboursement assurance sur emprunt", "66", 6, "D")
            if profil_perso:
                total_m, cap_m, int_m = 749.90, 385.10, 364.80
                part_bnq = "BNP"
            else:
                total_m, cap_m, int_m = 800.00, 680.00, 120.00
                part_bnq = "BNP Paribas"
            id_op, ids = _inserer_piece(
                cursor,
                annee,
                d_err,
                "Échéance emprunt immobilier BNP (hors assurance)",
                [
                    ("16412", cap_m, 0.0),
                    ("66110", int_m, 0.0),
                    (cpt_bnq, 0.0, total_m),
                ],
                moyen_paiement="Prélèvement",
                tiers_nom=part_bnq,
            )
            _rapprocher(d_err, -total_m, "PRLV BNP ECHEANCE PRET", ids[cpt_bnq][0], "EAO")
            anomalie = {
                "code_anomalie": code,
                "titre": "Mensualité d'emprunt BNP sans part assurance (66120 oublié)",
                "indice": "Une échéance de prêt immobilier BNP ne contient que 16412 et 66110 : la part assurance emprunteur (66120) a été fondue dans le capital.",
                "solution": f"Pièce id {id_op} du {d_err} ({total_m:.2f} €) : ajouter la ligne assurance emprunteur 66120 et ajuster 16412.",
                "meta": {"id_op": id_op, "total": total_m},
            }

        cursor.execute(
            """
            INSERT INTO debug_defi_anomalies
            (annee, code_anomalie, titre, indice, solution, meta_json, cree_le)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                annee,
                anomalie["code_anomalie"],
                anomalie["titre"],
                anomalie["indice"],
                anomalie["solution"],
                json.dumps(anomalie["meta"], ensure_ascii=False),
                horodatage,
            ),
        )
        anomalies_creees.append(anomalie)

    return (
        anomalies_creees,
        delta_solde_bnq,
        nb_lignes_bnq_ajout,
        nb_rappro_ajout,
        besoin_abo_retard,
    )


def _trouver_enveloppe_pour_compte(
    id_compte: str, enveloppes: list[dict]
) -> str | None:
    """Retourne le compte enveloppe 517xx couvrant `id_compte`, ou None."""
    cpt = str(id_compte or "").strip()
    for env in enveloppes:
        excl = env.get("exclure", [])
        if any(cpt.startswith(ex) for ex in excl):
            continue
        if any(cpt.startswith(ch) for ch in env.get("charges", [])):
            return env["compte"]
    return None


def _initialiser_base_test_personnalisee(
    mois_debut: int,
    mois_fin: int,
    nb_erreurs: int,
    ex_cible: int,
    nb_erreurs_silencieuses: int | None,
    chemin_profil_json: str = "",
    chemin_ref_xml: str = "",
    chemin_ods: str = "",
) -> tuple[bool, str, dict]:
    """Initialise une base de test calibrée depuis un fichier unique `.json` (ou XML + ODS)."""
    import os
    import tempfile

    from modules.debug_profil_perso import (
        charger_fichier_profil_perso,
        extraire_profil_depuis_sources,
    )
    from modules.referentiels.referentiels_data import importer_pack_referentiels

    # 0. Valider et charger le profil AVANT toute réinitialisation de la base
    tmp_xml_path = ""
    if chemin_profil_json:
        ok_p, msg_p, profil = charger_fichier_profil_perso(
            chemin_json=chemin_profil_json,
            annee=ex_cible,
        )
        if not ok_p or profil is None:
            return False, msg_p, {}
        fd, tmp_xml_path = tempfile.mkstemp(prefix="comde_ref_", suffix=".xml")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f_tmp:
                f_tmp.write(profil["pack_referentiels_xml"])
        except OSError as exc:
            return False, f"Impossible de préparer le référentiel XML temporaire : {exc}", {}
        xml_a_importer = tmp_xml_path
    else:
        ok_p, msg_p, profil = extraire_profil_depuis_sources(
            chemin_ref_xml=chemin_ref_xml,
            chemin_ods=chemin_ods,
            annee=ex_cible,
        )
        if not ok_p or profil is None:
            return False, msg_p, {}
        xml_a_importer = chemin_ref_xml

    try:
        # 1. Socle propre + import natif du Pack XML (sans toucher aux fichiers config/ sur disque)
        ok_rst, msg_rst = reinitialiser_base_pour_tests()
        if not ok_rst:
            return False, f"Échec de la réinitialisation préalable : {msg_rst}", {}

        # Garantir que l'exercice cible existe dans la table `exercices` (FK plan_de_comptes/budget/etc.)
        conn_ex = bdd.get_connection()
        try:
            conn_ex.execute(
                "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (?, 0);",
                (ex_cible,),
            )
            conn_ex.commit()
        finally:
            conn_ex.close()

        session.definir_exercice_actif(ex_cible)
        ok_imp, msg_imp, _ = importer_pack_referentiels(
            chemin_xml=xml_a_importer,
            blocs=[
                "plan_de_comptes",
                "tiers",
                "banques",
                "abonnements",
                "budget_modele",
                "immobilisations",
            ],
            annee=ex_cible,
            mode_mise_a_jour=True,
        )
        if not ok_imp:
            return False, f"Échec import référentiel XML : {msg_imp}", {}
    finally:
        if tmp_xml_path and os.path.exists(tmp_xml_path):
            try:
                os.remove(tmp_xml_path)
            except OSError:
                pass

    synchroniser_tiers_depuis_plan(ex_cible)

    cpt_bnq = profil["compte_banque"]
    cpt_caisse = profil["compte_caisse"]
    iban_bnq = profil["iban_banque"]

    conn = bdd.get_connection()
    cur = conn.cursor()
    mouvements_banque: list[dict] = []
    nb_pieces = 0

    try:
        # Résoudre le compte bancaire principal et la caisse importés depuis le XML
        row_bnq = cur.execute(
            """
            SELECT cb.id_compte_banque
            FROM comptes_bancaires cb
            LEFT JOIN comptes_bancaires_liaisons l ON l.id_compte_banque = cb.id_compte_banque
            WHERE cb.type_compte = 'BANQUE'
            ORDER BY cb.est_principal DESC, (l.id_compte = ?) DESC, cb.id_compte_banque ASC
            LIMIT 1;
            """,
            (cpt_bnq,),
        ).fetchone()
        row_caisse = cur.execute(
            """
            SELECT id_compte_banque FROM comptes_bancaires
            WHERE type_compte = 'CAISSE'
            ORDER BY id_compte_banque ASC LIMIT 1;
            """
        ).fetchone()
        if row_bnq is None or row_caisse is None:
            conn.close()
            id_bnq_fb, id_caisse_fb = _garantir_comptes_bancaires_et_caisse()
            conn = bdd.get_connection()
            cur = conn.cursor()
            id_bnq = int(row_bnq["id_compte_banque"]) if row_bnq else id_bnq_fb
            id_caisse = int(row_caisse["id_compte_banque"]) if row_caisse else id_caisse_fb
        else:
            id_bnq = int(row_bnq["id_compte_banque"])
            id_caisse = int(row_caisse["id_compte_banque"])

        # 2. Bilan d'ouverture équilibré et aligné sur les immobilisations du XML
        date_ouv = _date_fr(ex_cible, 1, 1)
        lignes_ouv = profil["bilan_ouverture"]
        solde_ouv_bnq = Decimal("0.00")
        for c_o, d_o, cr_o in lignes_ouv:
            if c_o == cpt_bnq:
                solde_ouv_bnq += arrondir_decimal(d_o) - arrondir_decimal(cr_o)

        _, ids_ouv = _inserer_piece(
            cur,
            ex_cible,
            date_ouv,
            f"Bilan d'ouverture exercice {ex_cible} (profil personnalisé)",
            lignes_ouv,
            type_op="OUVERTURE",
        )
        id_mvt_ouv_bnq = ids_ouv[cpt_bnq][0] if cpt_bnq in ids_ouv else None
        nb_pieces += 1

        # Repérer les comptes 6511x (pensions) et 701xx (paies) déjà couverts par un abonnement
        cpts_abo_pensions: set[str] = set()
        abos_couvrent_paie = False
        for ab in profil["abonnements"]:
            for c_lg, d_lg, cr_lg in ab["lignes_modele"]:
                if d_lg > 0 and c_lg.startswith("6511"):
                    cpts_abo_pensions.add(c_lg)
                if cr_lg > 0 and c_lg.startswith("701"):
                    abos_couvrent_paie = True

        # 3. Génération mensuelle synthétique calibrée sur [mois_debut..mois_fin]
        enveloppes = profil["enveloppes"]
        for m in range(mois_debut, mois_fin + 1):
            enveloppes_a_rapatrier: dict[str, Decimal] = {}

            # 3a. Paies mensuelles ventilées (uniquement si non déjà couvertes par les abonnements du XML)
            if not abos_couvrent_paie:
                for paie in profil["paies_mensuelles"]:
                    d_paie = _date_fr(ex_cible, m, paie["jour"])
                    _, ids_p = _inserer_piece(
                        cur,
                        ex_cible,
                        d_paie,
                        f"{paie['libelle']} {m:02d}/{ex_cible}",
                        paie["lignes"],
                        moyen_paiement="Virement",
                        tiers_nom=paie.get("partenaire", "Employeur"),
                    )
                    nb_pieces += 1
                    if cpt_bnq in ids_p:
                        mouvements_banque.append(
                            {
                                "id_mouvement": ids_p[cpt_bnq][0],
                                "date_op": d_paie,
                                "montant": paie["montant_banque"],
                                "libelle_banque": paie["libelle_banque"],
                            }
                        )

            # 3b. Abonnements réels du référentiel XML (en respectant leurs mois actifs, ex: Taxe foncière en octobre uniquement)
            for ab in profil["abonnements"]:
                mois_actifs = ab.get("mois_actifs")
                if mois_actifs and m not in mois_actifs:
                    continue
                lignes_ab = ab["plan_par_mois"].get(m) or ab["lignes_modele"]
                if not lignes_ab:
                    continue
                d_ab = _date_fr(ex_cible, m, ab["jour"])
                # Calculer l'impact bancaire net sur cpt_bnq
                impact_bnq = sum(
                    (arrondir_decimal(d) - arrondir_decimal(c) for cpt, d, c in lignes_ab if cpt == cpt_bnq),
                    Decimal("0.00"),
                )
                id_op_ab, ids_ab = _inserer_piece(
                    cur,
                    ex_cible,
                    d_ab,
                    f"{ab['libelle']} {m:02d}/{ex_cible}",
                    lignes_ab,
                    moyen_paiement=ab["moyen_paiement"] if impact_bnq != 0 else None,
                    tiers_nom=ab["partenaire"] or ab["libelle"].split("-")[0].strip()[:24],
                )
                nb_pieces += 1
                # Relier la pièce à son échéance d'abonnement (fidèle à la prod -> évite les faux doublons entre 2 abonnements distincts)
                row_ech_ab = cur.execute(
                    """
                    SELECT ae.id_echeance
                    FROM abonnements_echeances ae
                    JOIN abonnements a ON a.id_abonnement = ae.id_abonnement
                    WHERE ae.annee = ? AND ae.mois = ? AND ae.id_op IS NULL
                      AND a.libelle = ?
                    ORDER BY ae.id_echeance ASC
                    LIMIT 1;
                    """,
                    (ex_cible, m, ab["libelle"]),
                ).fetchone()
                if row_ech_ab is not None:
                    cur.execute(
                        "UPDATE abonnements_echeances SET id_op = ?, statut = 'COMPTABILISEE' WHERE id_echeance = ?;",
                        (id_op_ab, int(row_ech_ab["id_echeance"])),
                    )
                if cpt_bnq in ids_ab and impact_bnq != 0:
                    mouvements_banque.append(
                        {
                            "id_mouvement": ids_ab[cpt_bnq][0],
                            "date_op": d_ab,
                            "montant": to_float(impact_bnq),
                            "libelle_banque": f"PRLV {ab['libelle'][:28].upper()}",
                        }
                    )
                # Suivre les charges d'abonnements éventuellement couvertes par une enveloppe
                for cpt_lg, d_lg, _ in lignes_ab:
                    if d_lg > 0 and cpt_lg.startswith("6"):
                        env_cible = _trouver_enveloppe_pour_compte(cpt_lg, enveloppes)
                        if env_cible:
                            enveloppes_a_rapatrier[env_cible] = arrondir_decimal(
                                enveloppes_a_rapatrier.get(env_cible, Decimal("0.00"))
                                + arrondir_decimal(d_lg)
                            )

            # 3c. Pensions alimentaires (si non déjà en abonnement)
            for pen in profil["pensions"]:
                if pen["compte"] in cpts_abo_pensions:
                    continue
                d_pen = _date_fr(ex_cible, m, 3)
                mnt_pen = pen["montant"]
                lib_cpt = profil["comptes_meta"].get(pen["compte"], {}).get("libelle", "Pension alimentaire")
                _, ids_pen = _inserer_piece(
                    cur,
                    ex_cible,
                    d_pen,
                    f"{lib_cpt} {m:02d}/{ex_cible}",
                    [(pen["compte"], mnt_pen, 0.0), (cpt_bnq, 0.0, mnt_pen)],
                    moyen_paiement="Virement",
                    tiers_nom="MEMBRE FAMILLE",
                )
                nb_pieces += 1
                mouvements_banque.append(
                    {
                        "id_mouvement": ids_pen[cpt_bnq][0],
                        "date_op": d_pen,
                        "montant": -mnt_pen,
                        "libelle_banque": f"VIR {lib_cpt[:26].upper()}",
                    }
                )

            # 3d. Dépenses variables calibrées sur l'ODS / budget
            for idx_v, item_v in enumerate(profil["depenses_variables"]):
                cpt_v = item_v["compte"]
                freq = max(1, int(item_v.get("freq_mensuelle", 1)))
                m_min = float(item_v.get("montant_min", 15.0))
                m_max = max(m_min, float(item_v.get("montant_max", m_min + 10.0)))
                mp_v = item_v.get("moyen_paiement", "Carte bancaire")
                if mp_v == "Espèces":
                    mp_v = "Carte bancaire"
                exemples = item_v.get("exemples") or [(f"Dépense {cpt_v}", "Divers")]
                for k in range(freq):
                    lib_ex, part_ex = exemples[(m + k + idx_v) % len(exemples)]
                    jour_v = min(26, max(2, 3 + ((idx_v * 3 + k * 7) % 23)))
                    d_v = _date_fr(ex_cible, m, jour_v)
                    mnt_v = to_float(random.uniform(m_min, m_max))
                    if mnt_v < 1.0:
                        mnt_v = 5.00
                    _, ids_v = _inserer_piece(
                        cur,
                        ex_cible,
                        d_v,
                        f"{lib_ex} ({m:02d}/{ex_cible})",
                        [(cpt_v, mnt_v, 0.0), (cpt_bnq, 0.0, mnt_v)],
                        moyen_paiement=mp_v,
                        tiers_nom=part_ex,
                    )
                    nb_pieces += 1
                    mouvements_banque.append(
                        {
                            "id_mouvement": ids_v[cpt_bnq][0],
                            "date_op": d_v,
                            "montant": -mnt_v,
                            "libelle_banque": f"CB {part_ex[:24].upper()}",
                        }
                    )
                    env_cible = _trouver_enveloppe_pour_compte(cpt_v, enveloppes)
                    if env_cible:
                        enveloppes_a_rapatrier[env_cible] = arrondir_decimal(
                            enveloppes_a_rapatrier.get(env_cible, Decimal("0.00"))
                            + arrondir_decimal(mnt_v)
                        )

            # 3e. Rapatriement propre des enveloppes livret consommées ce mois-ci
            for cpt_env, mnt_rap in sorted(enveloppes_a_rapatrier.items()):
                if mnt_rap <= Decimal("0.00"):
                    continue
                d_rap = _date_fr(ex_cible, m, 27)
                mnt_f = to_float(mnt_rap)
                _, ids_rap = _inserer_piece(
                    cur,
                    ex_cible,
                    d_rap,
                    f"Rapatriement enveloppe {cpt_env} ({m:02d}/{ex_cible})",
                    [(cpt_bnq, mnt_f, 0.0), (cpt_env, 0.0, mnt_f)],
                    moyen_paiement="Virement",
                )
                nb_pieces += 1
                mouvements_banque.append(
                    {
                        "id_mouvement": ids_rap[cpt_bnq][0],
                        "date_op": d_rap,
                        "montant": mnt_f,
                        "libelle_banque": f"VIR RAPATRIEMENT {cpt_env}",
                    }
                )

            # 3f. Retrait DAB + petite dépense espèces (caisse toujours positive)
            if cpt_caisse in profil["comptes_meta"]:
                mnt_dab = float(profil.get("retrait_dab", 50.0))
                d_dab = _date_fr(ex_cible, m, 12)
                _, ids_dab = _inserer_piece(
                    cur,
                    ex_cible,
                    d_dab,
                    f"DAB – Retrait espèces {m:02d}/{ex_cible}",
                    [(cpt_caisse, mnt_dab, 0.0), (cpt_bnq, 0.0, mnt_dab)],
                    moyen_paiement="Carte bancaire",
                )
                nb_pieces += 1
                mouvements_banque.append(
                    {
                        "id_mouvement": ids_dab[cpt_bnq][0],
                        "date_op": d_dab,
                        "montant": -mnt_dab,
                        "libelle_banque": "RETRAIT DAB ESPECES",
                    }
                )
                ex_caisse = profil.get("depenses_caisse") or []
                if ex_caisse:
                    dc = ex_caisse[(m - 1) % len(ex_caisse)]
                    cpt_dc = dc["compte"]
                    lib_dc = dc["libelle"]
                    part_dc = dc["partenaire"]
                    mnt_dc = min(to_float(dc["montant"]), to_float(mnt_dab * 0.65))
                else:
                    cpt_dc = "60641"
                    lib_dc = f"Boulangerie / Marché espèces {m:02d}/{ex_cible}"
                    part_dc = "BOULANGERIE"
                    mnt_dc = to_float(mnt_dab * 0.45)
                if mnt_dc >= 1.0 and cpt_dc in profil["comptes_meta"]:
                    _inserer_piece(
                        cur,
                        ex_cible,
                        _date_fr(ex_cible, m, 19),
                        lib_dc,
                        [(cpt_dc, mnt_dc, 0.0), (cpt_caisse, 0.0, mnt_dc)],
                        tiers_nom=part_dc,
                    )
                    nb_pieces += 1

        # 4. Tiers réalistes (1 payé & lettré, 1 dette future, 1 créance future)
        date_jour = session.obtenir_date_du_jour()
        dt_future = date_jour + timedelta(days=12)
        date_ech_future = (
            dt_future.strftime("%d/%m/%Y")
            if dt_future.year == ex_cible
            else _date_fr(ex_cible, 12, 28)
        )
        date_fact = _date_fr(ex_cible, mois_debut, 6)
        date_regl = _date_fr(ex_cible, mois_debut, 9)
        _, ids_f = _inserer_piece(
            cur,
            ex_cible,
            date_fact,
            "Facture assurance habitation annuelle (MAIF)",
            [("61600", 180.00, 0.0), ("40160", 0.0, 180.00)],
            date_echeance=date_regl,
            tiers_nom="MAIF",
        )
        _, ids_r = _inserer_piece(
            cur,
            ex_cible,
            date_regl,
            "Règlement assurance habitation (MAIF)",
            [("40160", 180.00, 0.0), (cpt_bnq, 0.0, 180.00)],
            moyen_paiement="Virement",
            tiers_nom="MAIF",
        )
        nb_pieces += 2
        mouvements_banque.append(
            {
                "id_mouvement": ids_r[cpt_bnq][0],
                "date_op": date_regl,
                "montant": -180.00,
                "libelle_banque": "VIR MAIF ASSURANCE",
            }
        )
        _inserer_piece(
            cur,
            ex_cible,
            _date_fr(ex_cible, mois_fin, 25),
            "Facture téléphonie mobile (à régler)",
            [("62620", 36.06, 0.0), ("40160", 0.0, 36.06)],
            date_echeance=date_ech_future,
            tiers_nom="BOUYGUES",
        )
        _inserer_piece(
            cur,
            ex_cible,
            _date_fr(ex_cible, mois_fin, 26),
            "Remboursement sécurité sociale attendu",
            [("43100", 48.00, 0.0), ("74110", 0.0, 48.00)],
            date_echeance=date_ech_future,
            tiers_nom="CPAM",
        )
        nb_pieces += 2

        # 5. Budget prévisionnel depuis budget_modele du XML, borné à [0, mois_debut..mois_fin]
        cur.execute("DELETE FROM budget_lignes WHERE annee = ?;", (ex_cible,))
        nb_budget = 0
        for mois_c in [0] + list(range(mois_debut, mois_fin + 1)):
            for lb in profil["budget_modele"]:
                cur.execute(
                    """
                    INSERT OR REPLACE INTO budget_lignes
                    (annee, mois, id_rubrique, id_compte, montant)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (
                        ex_cible,
                        mois_c,
                        lb["id_rubrique"],
                        lb["id_compte"],
                        lb["montant"],
                    ),
                )
                nb_budget += 1

        # 6. Relevé bancaire de test correspondant exactement aux mouvements cpt_bnq
        mouvements_banque.sort(key=lambda x: datetime.strptime(x["date_op"], "%d/%m/%Y"))
        id_import, nb_lignes_bnq, nb_rappro = _generer_releve_et_rapprochements(
            cur,
            id_bnq,
            ex_cible,
            mois_debut,
            mois_fin,
            mouvements_banque,
            id_mvt_ouverture_bnq=id_mvt_ouv_bnq,
            solde_initial_bnq=solde_ouv_bnq,
            iban=iban_bnq,
        )

        # 7. Injection optionnelle des X erreurs du défi (adaptées au profil)
        (
            anomalies,
            delta_anomalies_bnq,
            nb_lignes_bnq_ajout,
            nb_rappro_ajout,
            besoin_abo_retard,
        ) = _injecter_anomalies_defi(
            cur,
            ex_cible,
            mois_debut,
            mois_fin,
            nb_erreurs,
            id_bnq,
            id_import,
            nb_erreurs_silencieuses=nb_erreurs_silencieuses,
            profil_perso=profil,
        )
        nb_lignes_bnq += nb_lignes_bnq_ajout
        nb_rappro += nb_rappro_ajout

        # 8. Aligner les échéances d'abonnements importés sur [mois_debut..mois_fin] (+ 1 mois A_VENIR)
        mois_fin_abo = min(12, mois_fin + 1)
        cur.execute(
            """
            UPDATE abonnements_echeances
            SET statut = 'COMPTABILISEE'
            WHERE annee = ? AND mois <= ?;
            """,
            (ex_cible, mois_fin),
        )
        cur.execute(
            """
            DELETE FROM abonnements_echeances
            WHERE annee = ? AND mois > ?;
            """,
            (ex_cible, mois_fin_abo),
        )

        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de l'initialisation personnalisée : {exc}", {}
    finally:
        conn.close()

    # 9. Lettrage de la facture d'assurance payée
    lettrer_mouvements_manuellement(
        "40160", [ids_f["40160"][0], ids_r["40160"][0]], annee=ex_cible
    )

    # 10. Si ABONNEMENT_EN_RETARD a été tiré, ajouter un abonnement en retard A_VENIR
    if besoin_abo_retard:
        pool_abo_perso = [
            ("Abonnement Streaming Audio (Spotify)", "64312", "Streaming audio", "643", 11.99),
            ("Abonnement Salle de Sport", "64361", "Sport", "643", 29.90),
            ("Forfait Téléphonie Mobile", "62620", "Téléphonie", "62", 15.99),
        ]
        # Privilégier un compte déjà présent dans le plan du profil
        cands_valides = [x for x in pool_abo_perso if x[1] in profil["comptes_meta"]]
        lib_ab, cpt_ab, lib_cpt_ab, par_cpt_ab, mnt_ab = random.choice(
            cands_valides or pool_abo_perso
        )
        conn_ens = bdd.get_connection()
        try:
            _assurer_compte_existe(
                conn_ens.cursor(), ex_cible, cpt_ab, lib_cpt_ab, par_cpt_ab, 6, "D"
            )
            conn_ens.commit()
        finally:
            conn_ens.close()
        jour_ab = random.randint(3, 12)
        ok_ab3, _, id_ab3 = creer_abonnement(
            libelle=lib_ab,
            date_debut=_date_fr(ex_cible, mois_debut, jour_ab),
            date_fin=_date_fr(ex_cible, mois_debut, 28),
            jour_prelevement=jour_ab,
            montant=mnt_ab,
            compte_debit=cpt_ab,
            compte_credit=cpt_bnq,
            moyen_paiement="Prélèvement",
            annee=ex_cible,
        )
        if ok_ab3 and id_ab3:
            conn_ar = bdd.get_connection()
            try:
                ech = conn_ar.execute(
                    """
                    SELECT id_echeance, date_echeance
                    FROM abonnements_echeances
                    WHERE id_abonnement = ? AND annee = ?
                    ORDER BY mois ASC LIMIT 1;
                    """,
                    (id_ab3, ex_cible),
                ).fetchone()
                if ech:
                    horodatage_ar = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
                    an_abo = {
                        "code_anomalie": "ABONNEMENT_EN_RETARD",
                        "titre": "Échéance d'abonnement en retard (A_VENIR)",
                        "indice": "Une échéance d'abonnement passée n'a pas encore été comptabilisée (Menu 1.3 Abonnements).",
                        "solution": f"Abonnement '{lib_ab}' ({mnt_ab:.2f} €, échéance du {ech['date_echeance']}) resté en A_VENIR : comptabiliser dans Abonnements.",
                        "meta": {"id_echeance": int(ech["id_echeance"]), "id_abonnement": int(id_ab3)},
                    }
                    conn_ar.execute(
                        """
                        INSERT INTO debug_defi_anomalies
                        (annee, code_anomalie, titre, indice, solution, meta_json, cree_le)
                        VALUES (?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            ex_cible,
                            an_abo["code_anomalie"],
                            an_abo["titre"],
                            an_abo["indice"],
                            an_abo["solution"],
                            json.dumps(an_abo["meta"], ensure_ascii=False),
                            horodatage_ar,
                        ),
                    )
                    conn_ar.commit()
                    anomalies.append(an_abo)
            finally:
                conn_ar.close()

    # 11. Contrôle de concordance bancaire à jour
    solde_fin_bnq = (
        solde_ouv_bnq
        + sum((arrondir_decimal(m["montant"]) for m in mouvements_banque), Decimal("0.00"))
        + delta_anomalies_bnq
    )
    enregistrer_controle_bancaire(
        id_compte_banque=id_bnq,
        solde_releve=to_float(solde_fin_bnq),
        commentaire=f"Contrôle initial base perso M{mois_debut:02d}-M{mois_fin:02d}",
        annee=ex_cible,
    )

    resume = {
        "annee": ex_cible,
        "mois_debut": mois_debut,
        "mois_fin": mois_fin,
        "mode": "personnalise",
        "ods_utilise": profil["ods_utilise"],
        "nb_pieces": nb_pieces,
        "nb_budget": nb_budget,
        "nb_lignes_banque": nb_lignes_bnq,
        "nb_rapprochees": nb_rappro,
        "nb_a_rapprocher": nb_lignes_bnq - nb_rappro,
        "nb_erreurs_defi": len(anomalies),
        "id_compte_banque": id_bnq,
        "id_caisse": id_caisse,
    }
    tag_src = "XML + ODS" if profil["ods_utilise"] else "XML seul"
    msg_defi = (
        f" | Défi d'audit : {len(anomalies)} erreur(s) dissimulée(s) !"
        if anomalies
        else " | Base 100 % propre (0 anomalie volontaire)."
    )
    return (
        True,
        f"Base PERSONNALISÉE ({tag_src}) {ex_cible} (M{mois_debut:02d}→M{mois_fin:02d}) créée : "
        f"{nb_pieces} pièces, {nb_lignes_bnq} lignes relevé ({nb_lignes_bnq - nb_rappro} à rapprocher).{msg_defi}",
        resume,
    )


def initialiser_base_test_realiste(
    mois_debut: int = 1,
    mois_fin: int = 3,
    nb_erreurs: int = 0,
    annee: int | None = None,
    nb_erreurs_silencieuses: int | None = None,
    mode: str = "anonyme",
    chemin_profil_json: str = "",
    chemin_ref_xml: str = "",
    chemin_ods: str = "",
) -> tuple[bool, str, dict]:
    """Initialise une base de test réaliste et cohérente sur [mois_debut..mois_fin] avec défi optionnel.

    `mode` :
      - "anonyme" (défaut) : jeu générique sans données personnelles.
      - "personnalise" : calibré depuis un fichier unique `.json` (ou XML + ODS).
    """
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    mode_norm = str(mode or "anonyme").strip().lower()
    if mode_norm not in ("anonyme", "personnalise"):
        return False, f"Mode invalide : '{mode}' (attendu 'anonyme' ou 'personnalise').", {}
    if not (1 <= int(mois_debut) <= int(mois_fin) <= 12):
        return (
            False,
            "Période invalide : mois_debut et mois_fin doivent être entre 1 et 12 (début <= fin).",
            {},
        )
    if not (0 <= int(nb_erreurs) <= NB_ERREURS_DEFI_MAX):
        return (
            False,
            f"Nombre d'erreurs invalide (attendu entre 0 et {NB_ERREURS_DEFI_MAX}).",
            {},
        )
    if nb_erreurs_silencieuses is not None:
        nb_sil_min = max(0, int(nb_erreurs) - NB_ERREURS_CONTROLE_MAX)
        nb_sil_max = min(int(nb_erreurs), NB_ERREURS_SILENCIEUSES_MAX)
        if not (nb_sil_min <= int(nb_erreurs_silencieuses) <= nb_sil_max):
            return (
                False,
                f"Nombre d'erreurs silencieuses invalide (attendu entre {nb_sil_min} et {nb_sil_max}).",
                {},
            )

    if mode_norm == "personnalise":
        return _initialiser_base_test_personnalisee(
            mois_debut=int(mois_debut),
            mois_fin=int(mois_fin),
            nb_erreurs=int(nb_erreurs),
            ex_cible=ex_cible,
            nb_erreurs_silencieuses=nb_erreurs_silencieuses,
            chemin_profil_json=chemin_profil_json,
            chemin_ref_xml=chemin_ref_xml,
            chemin_ods=chemin_ods,
        )

    mois_debut = int(mois_debut)
    mois_fin = int(mois_fin)
    nb_erreurs = int(nb_erreurs)

    # 1. Socle propre (conserve le plan de comptes et les banques, purge le reste)
    ok_rst, msg_rst = reinitialiser_base_pour_tests()
    if not ok_rst:
        return False, f"Échec de la réinitialisation préalable : {msg_rst}", {}

    session.definir_exercice_actif(ex_cible)
    _garantir_plan_comptes_pret(ex_cible)
    id_bnq, id_caisse = _garantir_comptes_bancaires_et_caisse()
    synchroniser_tiers_depuis_plan(ex_cible)

    conn = bdd.get_connection()
    cur = conn.cursor()
    mouvements_banque: list[dict] = []
    nb_pieces = 0

    try:
        # 2. Bilan d'ouverture équilibré au 01/01/<annee> (zéro compte à l'envers)
        date_ouv = _date_fr(ex_cible, 1, 1)
        _, ids_ouv = _inserer_piece(
            cur,
            ex_cible,
            date_ouv,
            f"Bilan d'ouverture exercice {ex_cible}",
            [
                ("51210", 3500.00, 0.0),   # CCJ BNP
                ("53010", 200.00, 0.0),    # Porte-monnaie
                ("27110", 8000.00, 0.0),   # Épargne de précaution
                ("51710", 1200.00, 0.0),   # Enveloppe Entretien voiture
                ("51720", 1500.00, 0.0),   # Enveloppe Vacances
                ("21830", 1800.00, 0.0),   # Matériel Hitech (aligné sur fiche immo)
                ("28183", 0.0, 600.00),    # Amortissements antérieurs Hitech
                ("16412", 0.0, 5000.00),   # Emprunt immobilier BNP
                ("10100", 0.0, 10600.00),  # Patrimoine initial (équilibre exact)
            ],
            type_op="OUVERTURE",
        )
        id_mvt_ouv_bnq = ids_ouv["51210"][0]
        nb_pieces += 1

        # 3. Écritures mensuelles réalistes sur [mois_debut..mois_fin]
        variations_courses = [412.40, 438.90, 425.15, 441.20, 418.60, 430.00]
        variations_carburant = [98.50, 112.20, 104.80, 109.40, 96.30, 115.00]
        variations_resto = [58.00, 72.50, 64.00, 69.90, 55.40, 74.00]

        for m in range(mois_debut, mois_fin + 1):
            v_idx = (m - 1) % 6
            ops_mois = [
                (
                    _date_fr(ex_cible, m, 2),
                    f"Salaire mensuel {m:02d}/{ex_cible}",
                    "VIR SALAIRE EMPLOYEUR",
                    [("51210", 3200.00, 0.0), ("70110", 0.0, 3200.00)],
                    "Virement",
                    3200.00,
                    "Employeur",
                ),
                (
                    _date_fr(ex_cible, m, 5),
                    f"Échéance emprunt immobilier BNP {m:02d}/{ex_cible}",
                    "PRLV BNP ECHEANCE PRET",
                    [
                        ("16412", 650.00, 0.0),
                        ("66110", 120.00, 0.0),
                        ("66120", 30.00, 0.0),
                        ("51210", 0.0, 800.00),
                    ],
                    "Prélèvement",
                    -800.00,
                    "BNP Paribas",
                ),
                (
                    _date_fr(ex_cible, m, 8),
                    f"Abonnement Internet Fibre {m:02d}/{ex_cible}",
                    "PRLV FIBRE OPERATEUR",
                    [("62630", 39.99, 0.0), ("51210", 0.0, 39.99)],
                    "Prélèvement",
                    -39.99,
                    "Free",
                ),
                (
                    _date_fr(ex_cible, m, 10),
                    f"Courses alimentaires supermarché {m:02d}/{ex_cible}",
                    "CB SUPERMARCHE COURSES",
                    [("60641", variations_courses[v_idx], 0.0), ("51210", 0.0, variations_courses[v_idx])],
                    "Carte bancaire",
                    -variations_courses[v_idx],
                    "Carrefour",
                ),
                (
                    _date_fr(ex_cible, m, 14),
                    f"Carburant station-service {m:02d}/{ex_cible}",
                    "CB STATION CARBURANT",
                    [("64210", variations_carburant[v_idx], 0.0), ("51210", 0.0, variations_carburant[v_idx])],
                    "Carte bancaire",
                    -variations_carburant[v_idx],
                    "TotalEnergies",
                ),
                (
                    _date_fr(ex_cible, m, 18),
                    f"Cotisation Mutuelle ALAN {m:02d}/{ex_cible}",
                    "PRLV MUTUELLE ALAN",
                    [("61620", 95.00, 0.0), ("51210", 0.0, 95.00)],
                    "Prélèvement",
                    -95.00,
                    "ALAN",
                ),
                (
                    _date_fr(ex_cible, m, 20),
                    f"Virement Épargne de précaution {m:02d}/{ex_cible}",
                    "VIR VERS LIVRET EPARGNE",
                    [("27110", 300.00, 0.0), ("51210", 0.0, 300.00)],
                    "Virement",
                    -300.00,
                    None,
                ),
                (
                    _date_fr(ex_cible, m, 22),
                    f"Restaurant familial {m:02d}/{ex_cible}",
                    "CB RESTAURANT LE BISTROT",
                    [("64321", variations_resto[v_idx], 0.0), ("51210", 0.0, variations_resto[v_idx])],
                    "Carte bancaire",
                    -variations_resto[v_idx],
                    "Le Bistrot",
                ),
            ]
            for d_op, lib, lib_bnq, lignes, mp, mnt_bnq, t_nom in ops_mois:
                _, ids = _inserer_piece(
                    cur, ex_cible, d_op, lib, lignes, moyen_paiement=mp, tiers_nom=t_nom
                )
                nb_pieces += 1
                mouvements_banque.append(
                    {
                        "id_mouvement": ids["51210"][0],
                        "date_op": d_op,
                        "montant": mnt_bnq,
                        "libelle_banque": lib_bnq,
                    }
                )

            # Petite dépense en espèces sur la caisse 53010 (15 €/mois -> reste largement positif)
            _inserer_piece(
                cur,
                ex_cible,
                _date_fr(ex_cible, m, 24),
                f"Boulangerie espèces {m:02d}/{ex_cible}",
                [("60641", 15.00, 0.0), ("53010", 0.0, 15.00)],
                tiers_nom="Boulangerie Artisanale",
            )
            nb_pieces += 1

        # 4. Tiers réalistes : 1 payé & lettré, 1 dette non échue, 1 créance non échue
        date_jour = session.obtenir_date_du_jour()
        dt_future = date_jour + timedelta(days=12)
        if dt_future.year != ex_cible:
            date_ech_future = _date_fr(ex_cible, 12, 28)
        else:
            date_ech_future = dt_future.strftime("%d/%m/%Y")

        date_fact = _date_fr(ex_cible, mois_debut, 6)
        date_regl = _date_fr(ex_cible, mois_debut, 9)
        _, ids_f = _inserer_piece(
            cur,
            ex_cible,
            date_fact,
            "Facture assurance habitation annuelle",
            [("61600", 180.00, 0.0), ("40160", 0.0, 180.00)],
            date_echeance=date_regl,
            tiers_nom="MAIF",
        )
        _, ids_r = _inserer_piece(
            cur,
            ex_cible,
            date_regl,
            "Règlement assurance habitation",
            [("40160", 180.00, 0.0), ("51210", 0.0, 180.00)],
            moyen_paiement="Virement",
            tiers_nom="MAIF",
        )
        nb_pieces += 2
        mouvements_banque.append(
            {
                "id_mouvement": ids_r["51210"][0],
                "date_op": date_regl,
                "montant": -180.00,
                "libelle_banque": "VIR ASSURANCE HABITATION",
            }
        )

        # Dette fournisseur à venir (non échue)
        _inserer_piece(
            cur,
            ex_cible,
            _date_fr(ex_cible, mois_fin, 25),
            "Facture téléphonie mobile (à régler)",
            [("62620", 49.90, 0.0), ("40160", 0.0, 49.90)],
            date_echeance=date_ech_future,
            tiers_nom="Orange",
        )
        # Créance à recevoir (non échue)
        _inserer_piece(
            cur,
            ex_cible,
            _date_fr(ex_cible, mois_fin, 26),
            "Remboursement sécurité sociale attendu",
            [("41160", 65.00, 0.0), ("74110", 0.0, 65.00)],
            date_echeance=date_ech_future,
            tiers_nom="CPAM",
        )
        id_part_free = _obtenir_ou_creer_partenaire_seeder(cur, "Free")
        id_part_bnp = _obtenir_ou_creer_partenaire_seeder(cur, "BNP Paribas")
        nb_pieces += 2

        # 5. Budget prévisionnel cohérent sur la période choisie
        nb_budget = _generer_budget_coherent_periode(cur, ex_cible, mois_debut, mois_fin)

        # 6. Relevé bancaire de test correspondant exactement aux mouvements 51210
        mouvements_banque.sort(key=lambda x: datetime.strptime(x["date_op"], "%d/%m/%Y"))
        id_import, nb_lignes_bnq, nb_rappro = _generer_releve_et_rapprochements(
            cur,
            id_bnq,
            ex_cible,
            mois_debut,
            mois_fin,
            mouvements_banque,
            id_mvt_ouverture_bnq=id_mvt_ouv_bnq,
        )

        # 7. Injection optionnelle des X erreurs du défi
        (
            anomalies,
            delta_anomalies_bnq,
            nb_lignes_bnq_ajout,
            nb_rappro_ajout,
            besoin_abo_retard,
        ) = _injecter_anomalies_defi(
            cur,
            ex_cible,
            mois_debut,
            mois_fin,
            nb_erreurs,
            id_bnq,
            id_import,
            nb_erreurs_silencieuses=nb_erreurs_silencieuses,
        )
        nb_lignes_bnq += nb_lignes_bnq_ajout
        nb_rappro += nb_rappro_ajout

        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de l'initialisation de la base de test : {exc}", {}
    finally:
        conn.close()

    # 8. Lettrage de la facture d'assurance payée (AA)
    lettrer_mouvements_manuellement(
        "40160", [ids_f["40160"][0], ids_r["40160"][0]], annee=ex_cible
    )

    # 9. Immobilisation corporelle alignée sur le 21830 / 28183 du bilan d'ouverture
    creer_immobilisation(
        libelle="Ordinateur portable Pro",
        id_compte_immo="21830",
        date_acquisition=_date_fr(ex_cible - 1, 1, 1),
        valeur_origine=1800.00,
        duree_annees=3,
        commentaire="Immobilisation de test alignée sur bilan d'ouverture",
    )

    # 10. Abonnements récurrents bornés à la période choisie (+ au max 1 mois A_VENIR
    #     pour tester le flux futur sans plomber la trésorerie du pire sur 12 mois)
    mois_fin_abo = min(12, mois_fin + 1)
    date_fin_abo = _date_fr(ex_cible, mois_fin_abo, 31)
    ok_ab1, _, id_ab1 = creer_abonnement(
        libelle="Abonnement Internet Fibre",
        date_debut=_date_fr(ex_cible, mois_debut, 8),
        date_fin=date_fin_abo,
        jour_prelevement=8,
        montant=39.99,
        compte_debit="62630",
        compte_credit="51210",
        moyen_paiement="Prélèvement",
        annee=ex_cible,
        id_partenaire=id_part_free,
    )
    ok_ab2, _, id_ab2 = creer_abonnement(
        libelle="Emprunt immobilier BNP",
        date_debut=_date_fr(ex_cible, mois_debut, 5),
        date_fin=date_fin_abo,
        jour_prelevement=5,
        montant=800.00,
        compte_debit="16412",
        compte_credit="51210",
        moyen_paiement="Prélèvement",
        annee=ex_cible,
        id_partenaire=id_part_bnp,
        lignes=[
            {"id_compte": "16412", "debit": 650.00, "credit": 0.0},
            {"id_compte": "66110", "debit": 120.00, "credit": 0.0},
            {"id_compte": "66120", "debit": 30.00, "credit": 0.0},
            {"id_compte": "51210", "debit": 0.0, "credit": 800.00},
        ],
    )
    # Marquer comme déjà comptabilisées les échéances couvertes jusqu'à mois_fin (et passées)
    conn_ab = bdd.get_connection()
    try:
        for id_ab in (id_ab1, id_ab2):
            if id_ab:
                conn_ab.execute(
                    """
                    UPDATE abonnements_echeances
                    SET statut = 'COMPTABILISEE'
                    WHERE id_abonnement = ? AND annee = ? AND mois <= ?;
                    """,
                    (id_ab, ex_cible, mois_fin),
                )
        conn_ab.commit()
    finally:
        conn_ab.close()

    # 10 bis. Si l'anomalie ABONNEMENT_EN_RETARD a été tirée, créer un abonnement avec une échéance passée A_VENIR
    if besoin_abo_retard:
        pool_abo = [
            ("Abonnement Streaming Audio", "64312", 11.99),
            ("Abonnement Salle de Sport", "64361", 29.90),
            ("Assurance Téléphone Mobile", "61600", 14.50),
            ("Forfait Téléphonie Mobile", "62620", 15.99),
        ]
        lib_ab, cpt_ab, mnt_ab = random.choice(pool_abo)
        jour_ab = random.randint(3, 12)
        ok_ab3, _, id_ab3 = creer_abonnement(
            libelle=lib_ab,
            date_debut=_date_fr(ex_cible, mois_debut, jour_ab),
            date_fin=_date_fr(ex_cible, mois_debut, 28),
            jour_prelevement=jour_ab,
            montant=mnt_ab,
            compte_debit=cpt_ab,
            compte_credit="51210",
            moyen_paiement="Prélèvement",
            annee=ex_cible,
        )
        if ok_ab3 and id_ab3:
            conn_ar = bdd.get_connection()
            try:
                ech = conn_ar.execute(
                    """
                    SELECT id_echeance, date_echeance
                    FROM abonnements_echeances
                    WHERE id_abonnement = ? AND annee = ?
                    ORDER BY mois ASC LIMIT 1;
                    """,
                    (id_ab3, ex_cible),
                ).fetchone()
                if ech:
                    horodatage_ar = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
                    an_abo = {
                        "code_anomalie": "ABONNEMENT_EN_RETARD",
                        "titre": "Échéance d'abonnement en retard (A_VENIR)",
                        "indice": "Une échéance d'abonnement passée n'a pas encore été comptabilisée (Menu 1.3 Abonnements).",
                        "solution": f"Abonnement '{lib_ab}' ({mnt_ab:.2f} €, échéance du {ech['date_echeance']}) resté en A_VENIR : comptabiliser dans Abonnements.",
                        "meta": {"id_echeance": int(ech["id_echeance"]), "id_abonnement": int(id_ab3)},
                    }
                    conn_ar.execute(
                        """
                        INSERT INTO debug_defi_anomalies
                        (annee, code_anomalie, titre, indice, solution, meta_json, cree_le)
                        VALUES (?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            ex_cible,
                            an_abo["code_anomalie"],
                            an_abo["titre"],
                            an_abo["indice"],
                            an_abo["solution"],
                            json.dumps(an_abo["meta"], ensure_ascii=False),
                            horodatage_ar,
                        ),
                    )
                    conn_ar.commit()
                    anomalies.append(an_abo)
            finally:
                conn_ar.close()

    # 11. Contrôle de concordance bancaire à jour (évite l'alerte concordance obsolète)
    solde_fin_bnq = (
        Decimal("3500.00")
        + sum(
            (arrondir_decimal(m["montant"]) for m in mouvements_banque), Decimal("0.00")
        )
        + delta_anomalies_bnq
    )
    enregistrer_controle_bancaire(
        id_compte_banque=id_bnq,
        solde_releve=to_float(solde_fin_bnq),
        commentaire=f"Contrôle initial base de test M{mois_debut:02d}-M{mois_fin:02d}",
        annee=ex_cible,
    )

    resume = {
        "annee": ex_cible,
        "mois_debut": mois_debut,
        "mois_fin": mois_fin,
        "nb_pieces": nb_pieces,
        "nb_budget": nb_budget,
        "nb_lignes_banque": nb_lignes_bnq,
        "nb_rapprochees": nb_rappro,
        "nb_a_rapprocher": nb_lignes_bnq - nb_rappro,
        "nb_erreurs_defi": len(anomalies),
        "id_compte_banque": id_bnq,
        "id_caisse": id_caisse,
    }
    msg_defi = (
        f" | Défi d'audit : {len(anomalies)} erreur(s) dissimulée(s) à trouver !"
        if anomalies
        else " | Base 100 % propre (0 anomalie volontaire)."
    )
    return (
        True,
        f"Base de test {ex_cible} (M{mois_debut:02d}→M{mois_fin:02d}) créée : "
        f"{nb_pieces} pièces, {nb_lignes_bnq} lignes relevé ({nb_lignes_bnq - nb_rappro} à rapprocher), "
        f"budget cohérent.{msg_defi}",
        resume,
    )


def _verifier_anomalie_corrigee(conn, annee: int, code: str, meta: dict) -> bool:
    """Vérifie dynamiquement dans la BDD si une anomalie du défi a été trouvée et corrigée."""
    cur = conn.cursor()

    if code == "DOUBLON_JOURNAL":
        row = cur.execute(
            """
            SELECT COUNT(*) AS n
            FROM operations o
            JOIN mouvements m ON m.id_op = o.id_op
            WHERE o.annee = ? AND o.date_op = ? AND o.libelle = ?
              AND m.id_compte = ? AND ABS(m.debit - ?) < 0.01;
            """,
            (
                annee,
                meta.get("date_op", ""),
                meta.get("libelle", ""),
                meta.get("compte", "64210"),
                float(meta.get("montant", 64.50)),
            ),
        ).fetchone()
        return int(row["n"]) <= 1

    if code == "COMPTE_ENVERS":
        row = cur.execute(
            """
            SELECT COALESCE(SUM(m.debit - m.credit), 0.0) AS solde
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ? AND m.id_compte = ?;
            """,
            (annee, meta.get("compte", "53010")),
        ).fetchone()
        return float(row["solde"]) >= -0.005

    if code == "TIERS_RETARD":
        id_mvt = meta.get("id_mouvement")
        if not id_mvt:
            return True
        row = cur.execute(
            """
            SELECT mt.code_lettrage, mt.date_echeance
            FROM mouvements m
            LEFT JOIN mouvements_tiers mt ON mt.id_mouvement = m.id_mouvement
            WHERE m.id_mouvement = ?;
            """,
            (id_mvt,),
        ).fetchone()
        if row is None:
            return True
        if (row["code_lettrage"] or "").strip():
            return True
        date_ech = (row["date_echeance"] or "").strip()
        if date_ech:
            try:
                dt_ech = datetime.strptime(date_ech, "%d/%m/%Y").date()
                if dt_ech >= session.obtenir_date_du_jour():
                    return True
            except ValueError:
                pass
        return False

    if code == "TIERS_SOLDE_NON_LETTRE":
        id_mvts = meta.get("id_mvts") or []
        if not id_mvts:
            return True
        placeholders = ",".join("?" for _ in id_mvts)
        row = cur.execute(
            f"""
            SELECT COUNT(*) AS n_non_lettres
            FROM mouvements m
            LEFT JOIN mouvements_tiers mt ON mt.id_mouvement = m.id_mouvement
            WHERE m.id_mouvement IN ({placeholders})
              AND (mt.code_lettrage IS NULL OR TRIM(mt.code_lettrage) = '');
            """,
            tuple(id_mvts),
        ).fetchone()
        return int(row["n_non_lettres"]) == 0

    if code == "TIERS_SANS_ECHEANCE":
        id_mvt = meta.get("id_mouvement")
        if not id_mvt:
            return True
        row = cur.execute(
            """
            SELECT mt.code_lettrage, mt.date_echeance
            FROM mouvements m
            LEFT JOIN mouvements_tiers mt ON mt.id_mouvement = m.id_mouvement
            WHERE m.id_mouvement = ?;
            """,
            (id_mvt,),
        ).fetchone()
        if row is None:
            return True
        return bool((row["code_lettrage"] or "").strip() or (row["date_echeance"] or "").strip())

    if code == "RELEVE_BANQUE_OUBLIE":
        id_rel = meta.get("id_releve_ligne")
        if not id_rel:
            return True
        row = cur.execute(
            """
            SELECT est_rapproche, est_ecarte
            FROM releves_lignes
            WHERE id_releve_ligne = ?;
            """,
            (id_rel,),
        ).fetchone()
        if row is None:
            return True
        return bool(row["est_rapproche"] or row["est_ecarte"])

    if code in ("COMPTE_ATTENTE_471", "VIREMENT_INTERNE_580"):
        cpt = meta.get("compte", "47100" if code == "COMPTE_ATTENTE_471" else "58000")
        row = cur.execute(
            """
            SELECT COALESCE(SUM(m.debit - m.credit), 0.0) AS solde
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ? AND TRIM(m.id_compte) = ?;
            """,
            (annee, cpt),
        ).fetchone()
        return abs(float(row["solde"])) < 0.005

    if code == "SUSPENS_BANCAIRE_ANCIEN":
        id_mvt = meta.get("id_mouvement")
        if not id_mvt:
            return True
        row = cur.execute(
            "SELECT id_compte, est_rapproche FROM mouvements WHERE id_mouvement = ?;",
            (id_mvt,),
        ).fetchone()
        if row is None:
            return True
        return bool(row["est_rapproche"]) or str(row["id_compte"]).strip() != "51210"

    if code == "ABONNEMENT_EN_RETARD":
        id_ech = meta.get("id_echeance")
        if not id_ech:
            return True
        row = cur.execute(
            "SELECT statut FROM abonnements_echeances WHERE id_echeance = ?;",
            (id_ech,),
        ).fetchone()
        if row is None:
            return True
        return str(row["statut"]) != "A_VENIR"

    if code == "PIECE_SANS_LIBELLE":
        id_op = meta.get("id_op")
        if not id_op:
            return True
        row = cur.execute(
            "SELECT libelle FROM operations WHERE id_op = ?;", (id_op,)
        ).fetchone()
        if row is None:
            return True
        return bool((row["libelle"] or "").strip())

    if code == "IMMO_SANS_FICHE":
        id_op = meta.get("id_op")
        cpt = meta.get("compte", "")
        if not id_op:
            return True
        has_21 = cur.execute(
            "SELECT 1 FROM mouvements WHERE id_op = ? AND TRIM(id_compte) = ?;",
            (id_op, cpt),
        ).fetchone()
        if not has_21:
            return True
        # Vérifie si une fiche d'immobilisation a été créée sur ce compte avec cette valeur
        montant = float(meta.get("montant", 0.0))
        fiche = cur.execute(
            """
            SELECT 1 FROM immobilisations
            WHERE TRIM(id_compte_immo) = ? AND ABS(valeur_origine - ?) < 0.01;
            """,
            (cpt, montant),
        ).fetchone()
        return fiche is not None

    if code == "FAUX_A_NOUVEAU":
        id_op = meta.get("id_op")
        if not id_op:
            return True
        row = cur.execute(
            "SELECT type_op FROM operations WHERE id_op = ?;", (id_op,)
        ).fetchone()
        if row is None:
            return True
        return str(row["type_op"] or "COURANTE").upper() != "OUVERTURE"

    if code in (
        "IMPUTATION_ERRONEE",
        "EPARGNE_EN_CHARGE",
        "RETRAIT_DAB_EN_CHARGE",
        "IMMO_PASSEE_EN_CHARGE",
        "INTERETS_EN_CAPITAL",
    ):
        id_op = meta.get("id_op")
        mauvais_cpt = meta.get("mauvais_compte", "")
        if not id_op or not mauvais_cpt:
            return True
        row_op = cur.execute(
            "SELECT 1 FROM operations WHERE id_op = ?;", (id_op,)
        ).fetchone()
        if row_op is None:
            return True
        encore = cur.execute(
            "SELECT 1 FROM mouvements WHERE id_op = ? AND TRIM(id_compte) = ?;",
            (id_op, mauvais_cpt),
        ).fetchone()
        return encore is None

    if code == "ERREUR_ZERO_EN_TROP":
        id_op = meta.get("id_op")
        montant_err = float(meta.get("montant_errone", 0.0))
        if not id_op:
            return True
        row = cur.execute(
            "SELECT MAX(debit) AS m FROM mouvements WHERE id_op = ?;", (id_op,)
        ).fetchone()
        if row is None or row["m"] is None:
            return True
        return abs(float(row["m"]) - montant_err) > 0.01

    if code == "MOYEN_PAIEMENT_MANQUANT":
        id_mvt = meta.get("id_mouvement")
        if not id_mvt:
            return True
        row_m = cur.execute(
            "SELECT 1 FROM mouvements WHERE id_mouvement = ?;", (id_mvt,)
        ).fetchone()
        if row_m is None:
            return True
        row_mp = cur.execute(
            """
            SELECT moyen_paiement FROM mouvements_moyens_paiement
            WHERE id_mouvement = ?;
            """,
            (id_mvt,),
        ).fetchone()
        return bool(row_mp and (row_mp["moyen_paiement"] or "").strip())

    if code == "EMPRUNT_NON_VENTILE":
        id_op = meta.get("id_op")
        if not id_op:
            return True
        row_op = cur.execute(
            "SELECT 1 FROM operations WHERE id_op = ?;", (id_op,)
        ).fetchone()
        if row_op is None:
            return True
        has_cap = cur.execute(
            "SELECT 1 FROM mouvements WHERE id_op = ? AND TRIM(id_compte) LIKE '164%';",
            (id_op,),
        ).fetchone()
        return has_cap is not None

    if code == "NOTE_ALERTE_PROVISOIRE":
        id_op = meta.get("id_op")
        mnt_prov = float(meta.get("montant_provisoire", 0.0))
        if not id_op:
            return True
        row_op = cur.execute(
            "SELECT commentaire_important FROM operations WHERE id_op = ?;", (id_op,)
        ).fetchone()
        if row_op is None:
            return True
        if int(row_op["commentaire_important"] or 0) == 0:
            return True
        row_m = cur.execute(
            "SELECT MAX(debit) AS m FROM mouvements WHERE id_op = ?;", (id_op,)
        ).fetchone()
        return row_m is None or row_m["m"] is None or abs(float(row_m["m"]) - mnt_prov) > 0.01

    if code == "AVOIR_INVERSE_CAISSE":
        id_op = meta.get("id_op")
        if not id_op:
            return True
        row_op = cur.execute(
            "SELECT 1 FROM operations WHERE id_op = ?;", (id_op,)
        ).fetchone()
        if row_op is None:
            return True
        row_c = cur.execute(
            "SELECT debit FROM mouvements WHERE id_op = ? AND TRIM(id_compte) = '53010';",
            (id_op,),
        ).fetchone()
        return row_c is None or float(row_c["debit"] or 0.0) > 0.0

    if code == "DOUBLON_REF_FACTURE":
        id1 = meta.get("id_op1")
        id2 = meta.get("id_op2")
        if not id1 or not id2:
            return True
        row = cur.execute(
            "SELECT COUNT(*) AS n FROM operations WHERE id_op IN (?, ?);", (id1, id2)
        ).fetchone()
        return int(row["n"]) <= 1

    if code == "TIERS_IMPUTATION_ATYPIQUE":
        id_mvt = meta.get("id_mouvement")
        cpt_err = str(meta.get("compte_errone") or "")
        if not id_mvt:
            return True
        row = cur.execute(
            """
            SELECT m.id_compte, r.nom
            FROM mouvements m
            LEFT JOIN mouvements_partenaires mp ON mp.id_mouvement = m.id_mouvement
            LEFT JOIN repertoire_tiers r ON r.id_partenaire = mp.id_partenaire
            WHERE m.id_mouvement = ?;
            """,
            (int(id_mvt),),
        ).fetchone()
        if row is None:
            return True
        return str(row["id_compte"]).strip() != cpt_err or str(row["nom"] or "") != str(meta.get("tiers_nom") or "")

    if code == "TIERS_DOUBLON_ORTHOGRAPHE":
        id_dup = meta.get("id_partenaire_doublon")
        if not id_dup:
            return True
        row = cur.execute(
            "SELECT actif FROM repertoire_tiers WHERE id_partenaire = ?;",
            (int(id_dup),),
        ).fetchone()
        return row is None or int(row["actif"] or 0) == 0

    if code == "ENVELOPPE_NON_RAPATRIEE":
        id_op = meta.get("id_op")
        if id_op:
            row_op = cur.execute(
                "SELECT 1 FROM operations WHERE id_op = ?;", (int(id_op),)
            ).fetchone()
            if row_op is None:
                return True
        cpt_env = str(meta.get("compte_enveloppe") or "51720")
        montant = float(meta.get("montant") or 0.0)
        credit_avant = float(meta.get("credit_avant") or 0.0)
        row_c = cur.execute(
            """
            SELECT COALESCE(SUM(m.credit), 0.0) AS tot_c
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ? AND TRIM(m.id_compte) = ?;
            """,
            (annee, cpt_env),
        ).fetchone()
        credit_apres = float(row_c["tot_c"] or 0.0)
        return (credit_apres - credit_avant) >= (montant - 0.01)

    if code == "PETIT_ECART_BANCAIRE_OFX":
        id_rel = meta.get("id_releve_ligne")
        if not id_rel:
            return True
        row = cur.execute(
            "SELECT est_rapproche, est_ecarte FROM releves_lignes WHERE id_releve_ligne = ?;",
            (int(id_rel),),
        ).fetchone()
        if row is None:
            return True
        return bool(row["est_rapproche"] or row["est_ecarte"])

    if code == "SANTE_NON_LETTREE":
        id_mvt_cre = meta.get("id_mouvement_creance")
        if not id_mvt_cre:
            return True
        row = cur.execute(
            """
            SELECT mt.code_lettrage
            FROM mouvements m
            LEFT JOIN mouvements_tiers mt ON mt.id_mouvement = m.id_mouvement
            WHERE m.id_mouvement = ?;
            """,
            (int(id_mvt_cre),),
        ).fetchone()
        if row is None:
            return True
        if (row["code_lettrage"] or "").strip():
            return True
        cpt = str(meta.get("compte") or "43100")
        row_s = cur.execute(
            """
            SELECT COALESCE(SUM(m.debit - m.credit), 0.0) AS solde
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ? AND TRIM(m.id_compte) = ?;
            """,
            (annee, cpt),
        ).fetchone()
        return abs(float(row_s["solde"] or 0.0)) < 0.005

    if code == "PAIE_MAL_VENTILEE":
        id_op = meta.get("id_op")
        if not id_op:
            return True
        row_op = cur.execute(
            "SELECT 1 FROM operations WHERE id_op = ?;", (int(id_op),)
        ).fetchone()
        if row_op is None:
            return True
        row_v = cur.execute(
            """
            SELECT COUNT(*) AS n
            FROM mouvements
            WHERE id_op = ? AND TRIM(id_compte) IN ('63510', '61610', '61620');
            """,
            (int(id_op),),
        ).fetchone()
        return int(row_v["n"] or 0) >= 1

    if code == "EMPRUNT_ASSURANCE_OUBLIEE":
        id_op = meta.get("id_op")
        if not id_op:
            return True
        row_op = cur.execute(
            "SELECT 1 FROM operations WHERE id_op = ?;", (int(id_op),)
        ).fetchone()
        if row_op is None:
            return True
        row_a = cur.execute(
            """
            SELECT COUNT(*) AS n
            FROM mouvements
            WHERE id_op = ? AND TRIM(id_compte) = '66120';
            """,
            (int(id_op),),
        ).fetchone()
        return int(row_a["n"] or 0) >= 1

    return False


def evaluer_defi_anomalies(annee: int | None = None) -> dict:
    """Évalue en temps réel la progression du défi d'audit sur l'exercice actif."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    conn = bdd.get_connection()
    try:
        rows = conn.execute(
            """
            SELECT id_defi, code_anomalie, titre, indice, solution, meta_json, cree_le
            FROM debug_defi_anomalies
            WHERE annee = ?
            ORDER BY id_defi ASC;
            """,
            (ex_cible,),
        ).fetchall()

        anomalies = []
        nb_corrigees = 0
        for r in rows:
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except Exception:
                meta = {}
            est_ok = _verifier_anomalie_corrigee(conn, ex_cible, r["code_anomalie"], meta)
            if est_ok:
                nb_corrigees += 1
            anomalies.append(
                {
                    "id_defi": int(r["id_defi"]),
                    "code_anomalie": r["code_anomalie"],
                    "est_silencieuse": r["code_anomalie"] in CODES_ANOMALIES_SILENCIEUSES,
                    "titre": r["titre"],
                    "indice": r["indice"],
                    "solution": r["solution"],
                    "cree_le": r["cree_le"],
                    "corrigee": est_ok,
                }
            )

        return {
            "annee": ex_cible,
            "actif": len(anomalies) > 0,
            "total": len(anomalies),
            "corrigees": nb_corrigees,
            "anomalies": anomalies,
        }
    finally:
        conn.close()


def effacer_defi_anomalies(annee: int | None = None) -> None:
    """Efface les anomalies mémorisées du défi pour l'exercice actif."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    conn = bdd.get_connection()
    try:
        conn.execute("DELETE FROM debug_defi_anomalies WHERE annee = ?;", (ex_cible,))
        conn.commit()
    finally:
        conn.close()
