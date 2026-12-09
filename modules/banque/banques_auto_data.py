# === DÉBUT MORCEAU 1/2 : SCORING & PASSE 1 (1 <-> 1) ===
import datetime
import itertools
import re
import unicodedata

from core.bdd import exercice_est_cloture
from modules.banque.banques_data import (
    lister_lignes_releve_exercice,
    lister_mouvements_comptables_banque,
    obtenir_compte_bancaire,
    valider_rapprochement,
)
from modules.comptabilite.abonnements_data import (
    comptabiliser_echeance,
    lister_echeances_a_venir_exercice,
    obtenir_lignes_echeance,
)
from modules.comptabilite.journal_data import (
    creer_operation_vide,
    definir_moyen_paiement_mouvement,
    enregistrer_mouvements_operation,
    obtenir_mouvements_operation,
    supprimer_operation_et_mouvements,
)
from modules.tiers.tiers_data import (
    lettrer_mouvements_manuellement,
    lister_echeancier_global,
)
from utils.filtre_moteur import distance_levenshtein
from utils.montants import arrondir_montant, sommer_montants, sont_equilibres

MOTS_BRUIT_BANQUE = {
    "vir",
    "virement",
    "sepa",
    "prlv",
    "prelevement",
    "cb",
    "carte",
    "chq",
    "cheque",
    "remise",
    "facture",
    "fact",
    "reglement",
    "paiement",
    "dup",
    "du",
    "de",
    "la",
    "le",
    "les",
    "des",
    "pour",
    "par",
    "en",
}


def _normaliser(texte: str) -> str:
    """Supprime les accents et passe en minuscules."""
    sans_accents = "".join(
        c
        for c in unicodedata.normalize("NFD", str(texte or ""))
        if unicodedata.category(c) != "Mn"
    )
    return sans_accents.lower().strip()


def _tokens_significatifs(texte: str) -> list[str]:
    """Extrait les mots-clés utiles d'un libellé bancaire ou comptable."""
    propre = re.sub(r"[^a-z0-9\s]", " ", _normaliser(texte))
    return [
        m
        for m in propre.split()
        if len(m) >= 2 and m not in MOTS_BRUIT_BANQUE and not m.isdigit()
    ]


def calculer_similarite_libelles(lib_releve: str, lib_compta: str) -> float:
    """Calcule un score de similarité entre 0.0 et 1.0 entre deux libellés."""
    toks_r = _tokens_significatifs(lib_releve)
    toks_c = _tokens_significatifs(lib_compta)
    if not toks_r or not toks_c:
        return 0.0

    correspondances = 0.0
    for tr in toks_r:
        meilleur = 0.0
        for tc in toks_c:
            if tr == tc or tr in tc or tc in tr:
                meilleur = 1.0
                break
            max_len = max(len(tr), len(tc))
            if max_len >= 4:
                dist = distance_levenshtein(tr, tc)
                sim = max(0.0, 1.0 - (dist / max_len))
                if sim >= 0.70 and sim > meilleur:
                    meilleur = sim
        correspondances += meilleur

    return min(1.0, correspondances / max(len(toks_r), len(toks_c)))


def _ecart_jours(date_fr_1: str, date_fr_2: str) -> int | None:
    """Retourne l'écart absolu en jours entre deux dates 'JJ/MM/AAAA'."""
    try:
        d1 = datetime.datetime.strptime(str(date_fr_1).strip(), "%d/%m/%Y").date()
        d2 = datetime.datetime.strptime(str(date_fr_2).strip(), "%d/%m/%Y").date()
        return abs((d1 - d2).days)
    except Exception:
        return None


def _charger_moyens_paiement_compta(ids_mouvements: list[int]) -> dict[int, str]:
    """Charge en une requête {id_mouvement: moyen_paiement} depuis mouvements_moyens_paiement."""
    if not ids_mouvements:
        return {}
    import core.bdd as bdd

    conn = bdd.get_connection()
    cur = conn.cursor()
    try:
        placeholders = ",".join("?" for _ in ids_mouvements)
        cur.execute(
            f"SELECT id_mouvement, moyen_paiement FROM mouvements_moyens_paiement WHERE id_mouvement IN ({placeholders});",
            [int(i) for i in ids_mouvements],
        )
        return {int(r["id_mouvement"]): r["moyen_paiement"] for r in cur.fetchall()}
    except Exception:
        return {}
    finally:
        conn.close()


def _detecter_moyen_ofx(lr: dict) -> str | None:
    """Déduit le moyen de paiement probable d'une ligne de relevé OFX."""
    trntype = str(lr.get("trntype") or "").upper().strip()
    checknum = str(lr.get("checknum") or "").strip()
    texte = _normaliser(f"{lr.get('libelle', '')} {lr.get('memo', '')}")

    if checknum or trntype == "CHECK" or any(k in texte for k in ("cheque", "chq", "remise chq", "remise cheques")):
        return "Chèque"
    if trntype in ("POS", "ATM") or any(
        k in texte for k in ("facture carte", "rembourst cb", "retrait dab", "paiement cb", "carte ")
    ):
        return "Carte bancaire"
    if trntype == "DIRECTDEBIT" or any(
        k in texte for k in ("prlv", "prelevement", "echeance pret", "cotisation", "commissions")
    ):
        return "Prélèvement"
    if trntype in ("XFER", "PAYMENT") or any(
        k in texte for k in ("vir sepa", "vir inst", "vir cpte", "virement")
    ):
        return "Virement"
    return None


def _calculer_bonus_moyen_paiement(lr: dict, moyen_compta: str | None) -> float:
    """Retourne +15.0 si le moyen saisi concorde avec l'OFX, -15.0 s'il contredit, 0.0 sinon."""
    if not moyen_compta or moyen_compta in ("Non renseigné", "Autres"):
        return 0.0
    moyen_ofx = _detecter_moyen_ofx(lr)
    if not moyen_ofx:
        return 0.0
    return 15.0 if moyen_ofx == moyen_compta else -15.0


def suggerer_rapprochements_1_pour_1(
    id_compte_banque: int,
    annee: int,
    tolerance_jours: int = 35,
    score_minimum: int = 45,
) -> list[dict]:
    """Passe 1 : propose des correspondances unitaires (1 ligne relevé <-> 1 écriture compta)."""
    lignes_rel = lister_lignes_releve_exercice(
        id_compte_banque, annee, uniquement_non_rapprochees=True
    )
    lignes_cpt = lister_mouvements_comptables_banque(
        id_compte_banque, annee, uniquement_non_rapproches=True
    )

    # Compter la fréquence de chaque montant pour détecter les montants uniques
    freq_rel: dict[float, int] = {}
    for lr in lignes_rel:
        m = round(float(lr["montant"]), 2)
        freq_rel[m] = freq_rel.get(m, 0) + 1

    freq_cpt: dict[float, int] = {}
    for mc in lignes_cpt:
        m = round(float(mc["montant_banque"]), 2)
        freq_cpt[m] = freq_cpt.get(m, 0) + 1

    moyens_cpt_map = _charger_moyens_paiement_compta([mc["id_mouvement"] for mc in lignes_cpt])

    candidats: list[dict] = []
    for lr in lignes_rel:
        m_rel = round(float(lr["montant"]), 2)
        for mc in lignes_cpt:
            m_cpt = round(float(mc["montant_banque"]), 2)
            if abs(m_rel - m_cpt) >= 0.005:
                continue

            ecart_j = _ecart_jours(lr["date_operation"], mc["date_op"])
            if ecart_j is None or ecart_j > tolerance_jours:
                continue

            # 50 pts montant exact + jusqu'à 25 pts date + jusqu'à 25 pts libellé
            pts_date = 25.0 * max(0.0, 1.0 - (ecart_j / max(1, tolerance_jours + 1)))
            sim_lib = calculer_similarite_libelles(lr["libelle"], mc["libelle_op"])
            pts_lib = 25.0 * sim_lib

            # Bonus de +15 pts si le montant est unique des deux côtés sur l'exercice
            bonus_unique = (
                15.0
                if (freq_rel.get(m_rel, 0) <= 6 and freq_cpt.get(m_cpt, 0) <= 6)
                else 0.0
            )
            mp_cpt = moyens_cpt_map.get(mc["id_mouvement"])
            bonus_mp = _calculer_bonus_moyen_paiement(lr, mp_cpt)
            score = max(0, min(100, int(round(50.0 + pts_date + pts_lib + bonus_unique + bonus_mp))))

            if score >= score_minimum:
                candidats.append(
                    {
                        "mode": "1-1",
                        "score": score,
                        "ecart_jours": ecart_j,
                        "similarite_libelle": round(sim_lib * 100),
                        "montant": m_rel,
                        "releve": lr,
                        "comptas": [mc],
                        "ids_releve": [lr["id"]],
                        "ids_mouvements": [mc["id_mouvement"]],
                    }
                )

    candidats.sort(
        key=lambda c: (-c["score"], c["ecart_jours"], c["releve"]["date_operation"])
    )

    rel_pris: set[int] = set()
    cpt_pris: set[int] = set()
    suggestions: list[dict] = []

    for cand in candidats:
        id_r = cand["releve"]["id"]
        id_m = cand["comptas"][0]["id_mouvement"]
        if id_r not in rel_pris and id_m not in cpt_pris:
            rel_pris.add(id_r)
            cpt_pris.add(id_m)
            suggestions.append(cand)

    return suggestions


# === FIN MORCEAU 1/2 : SCORING & PASSE 1 (1 <-> 1) ===


# === DÉBUT MORCEAU 2/2 : PASSE 2 (1 <-> N) & VALIDATION ===
def suggerer_rapprochements_1_pour_n(
    id_compte_banque: int,
    annee: int,
    tolerance_jours: int = 7,
    taille_max_lot: int = 4,
    score_minimum: int = 60,
    ids_releve_exclus: set[int] | None = None,
    ids_mouvements_exclus: set[int] | None = None,
) -> list[dict]:
    """Passe 2 : propose des regroupements (1 ligne relevé <-> N écritures compta de même signe)."""
    rel_exclus = set(ids_releve_exclus or set())
    cpt_exclus = set(ids_mouvements_exclus or set())

    lignes_rel = [
        l
        for l in lister_lignes_releve_exercice(
            id_compte_banque, annee, uniquement_non_rapprochees=True
        )
        if l["id"] not in rel_exclus
    ]
    lignes_cpt = [
        m
        for m in lister_mouvements_comptables_banque(
            id_compte_banque, annee, uniquement_non_rapproches=True
        )
        if m["id_mouvement"] not in cpt_exclus
    ]
    moyens_cpt_map = _charger_moyens_paiement_compta([mc["id_mouvement"] for mc in lignes_cpt])

    candidats_lots: list[dict] = []

    for lr in lignes_rel:
        m_rel = round(float(lr["montant"]), 2)
        if abs(m_rel) < 0.005:
            continue

        signe_rel = 1 if m_rel > 0 else -1

        pool_cpt: list[dict] = []
        for mc in lignes_cpt:
            m_cpt = round(float(mc["montant_banque"]), 2)
            if (1 if m_cpt > 0 else -1) != signe_rel:
                continue
            if abs(m_cpt) >= abs(m_rel) - 0.005:
                continue
            ecart_j = _ecart_jours(lr["date_operation"], mc["date_op"])
            if ecart_j is not None and ecart_j <= tolerance_jours:
                pool_cpt.append({"mc": mc, "montant": m_cpt, "ecart": ecart_j})

        pool_cpt.sort(key=lambda item: (item["ecart"], -abs(item["montant"])))
        pool_cpt = pool_cpt[:15]

        meilleur_lot_pour_ligne = None
        for k in range(2, min(taille_max_lot, len(pool_cpt)) + 1):
            for combo in itertools.combinations(pool_cpt, k):
                somme = round(sum(item["montant"] for item in combo), 2)
                if abs(somme - m_rel) >= 0.005:
                    continue

                ecart_moyen = sum(item["ecart"] for item in combo) / k
                sims = [
                    calculer_similarite_libelles(
                        lr["libelle"], item["mc"]["libelle_op"]
                    )
                    for item in combo
                ]
                sim_moyenne = sum(sims) / k

                pts_date = 25.0 * max(
                    0.0, 1.0 - (ecart_moyen / max(1, tolerance_jours + 1))
                )
                pts_lib = 20.0 * sim_moyenne
                bonus_mp_lot = (
                    sum(
                        _calculer_bonus_moyen_paiement(
                            lr, moyens_cpt_map.get(item["mc"]["id_mouvement"])
                        )
                        for item in combo
                    )
                    / k
                ) * (10.0 / 15.0)
                pts_lib += bonus_mp_lot
                malus_taille = 2.0 * (k - 2)
                score = int(round(55.0 + pts_date + pts_lib - malus_taille))

                if score >= score_minimum:
                    if (
                        meilleur_lot_pour_ligne is None
                        or score > meilleur_lot_pour_ligne["score"]
                    ):
                        meilleur_lot_pour_ligne = {
                            "mode": f"1-{k}",
                            "score": score,
                            "ecart_jours": round(ecart_moyen, 1),
                            "similarite_libelle": round(sim_moyenne * 100),
                            "montant": m_rel,
                            "releve": lr,
                            "comptas": [item["mc"] for item in combo],
                            "ids_releve": [lr["id"]],
                            "ids_mouvements": [
                                item["mc"]["id_mouvement"] for item in combo
                            ],
                        }

        if meilleur_lot_pour_ligne is not None:
            candidats_lots.append(meilleur_lot_pour_ligne)

    candidats_lots.sort(key=lambda c: (-c["score"], c["ecart_jours"]))

    rel_pris: set[int] = set()
    cpt_pris: set[int] = set()
    suggestions_lots: list[dict] = []

    for cand in candidats_lots:
        id_r = cand["releve"]["id"]
        ids_m = set(cand["ids_mouvements"])
        if id_r not in rel_pris and ids_m.isdisjoint(cpt_pris):
            rel_pris.add(id_r)
            cpt_pris.update(ids_m)
            suggestions_lots.append(cand)

    return suggestions_lots


def suggerer_rapprochements_tiers(
    id_compte_banque: int,
    annee: int,
    tolerance_jours: int = 30,
    score_minimum: int = 55,
    ids_releve_exclus: set[int] | None = None,
    ids_mouvements_tiers_exclus: set[int] | None = None,
) -> list[dict]:
    """Passe 3 : associe les lignes du relevé restantes aux créances/dettes tiers ouvertes.

    - Montant exact (Decimal) sur le reste à lettrer et même sens (+ créance / - dette).
    - Date de référence : date_echeance en priorité, sinon date_op en secours.
    - Fenêtre de date configurable (défaut : +/- 30 jours).
    - À la validation, génère l'écriture de règlement (512 <-> 4xxxx), lettre le tiers et rapproche la banque.
    """
    compte_banque = obtenir_compte_bancaire(id_compte_banque)
    if not compte_banque:
        return []

    comptes_rattaches = compte_banque.get("comptes_rattaches") or []
    if not comptes_rattaches:
        return []
    compte_512 = str(comptes_rattaches[0]).strip()

    rel_exclus = set(ids_releve_exclus or set())
    tiers_exclus = set(ids_mouvements_tiers_exclus or set())

    lignes_rel = [
        l
        for l in lister_lignes_releve_exercice(
            id_compte_banque, annee, uniquement_non_rapprochees=True
        )
        if l["id"] not in rel_exclus
    ]
    if not lignes_rel:
        return []

    echeances_brutes = [
        ec
        for ec in lister_echeancier_global(annee)
        if ec["id_mouvement"] not in tiers_exclus
    ]
    if not echeances_brutes:
        return []

    echeances_preparees: list[dict] = []
    for ec in echeances_brutes:
        deb_rest = arrondir_montant(ec.get("debit") or 0.0)
        cred_rest = arrondir_montant(ec.get("credit") or 0.0)
        if deb_rest > 0:
            montant_attendu = deb_rest
            nature = "CREANCE"
        elif cred_rest > 0:
            montant_attendu = -cred_rest
            nature = "DETTE"
        else:
            continue

        date_ech = str(ec.get("date_echeance") or "").strip()
        if date_ech and _ecart_jours(date_ech, date_ech) is not None:
            date_ref = date_ech
            source_date = "ECHEANCE"
        else:
            date_ref = str(ec.get("date_op") or "").strip()
            source_date = "DATE_OP"

        echeances_preparees.append(
            {
                "ec": ec,
                "montant_attendu": montant_attendu,
                "nature": nature,
                "date_ref": date_ref,
                "source_date": source_date,
            }
        )

    candidats: list[dict] = []
    for lr in lignes_rel:
        m_rel = arrondir_montant(lr["montant"])
        if abs(m_rel) < 0.01:
            continue

        compatibles = []
        for item in echeances_preparees:
            if not sont_equilibres(m_rel, item["montant_attendu"]):
                continue
            ecart_j = _ecart_jours(lr["date_operation"], item["date_ref"])
            if ecart_j is not None and ecart_j <= tolerance_jours:
                compatibles.append((item, ecart_j))

        if not compatibles:
            continue

        bonus_unique = 5.0 if len(compatibles) == 1 else 0.0

        for item, ecart_j in compatibles:
            ec = item["ec"]
            pts_date = 25.0 * max(
                0.0, 1.0 - (ecart_j / max(1, tolerance_jours + 1))
            )
            bonus_ech = 5.0 if item["source_date"] == "ECHEANCE" else 0.0
            sim_nom = calculer_similarite_libelles(lr["libelle"], ec["nom"])
            sim_complet = calculer_similarite_libelles(
                lr["libelle"], f"{ec['nom']} {ec['libelle_op']}"
            )
            sim_lib = max(sim_nom, sim_complet)
            pts_lib = 20.0 * sim_lib

            score = max(
                0,
                min(
                    100,
                    int(
                        round(
                            50.0 + pts_date + bonus_ech + pts_lib + bonus_unique
                        )
                    ),
                ),
            )

            if score >= score_minimum:
                candidats.append(
                    {
                        "mode": "TIERS",
                        "nature_tiers": item["nature"],
                        "score": score,
                        "ecart_jours": ecart_j,
                        "date_reference": item["date_ref"],
                        "source_date": item["source_date"],
                        "similarite_libelle": round(sim_lib * 100),
                        "montant": m_rel,
                        "releve": lr,
                        "tiers_mvt": ec,
                        "compte_banque_compta": compte_512,
                        "comptas": [
                            {
                                "id_compte": ec["id_tiers"],
                                "date_op": item["date_ref"],
                                "libelle_op": f"{ec['nom']} - {ec['libelle_op']}",
                                "montant_banque": item["montant_attendu"],
                            }
                        ],
                        "ids_releve": [lr["id"]],
                        "ids_mouvements": [],
                        "id_mouvement_tiers": ec["id_mouvement"],
                    }
                )

    candidats.sort(
        key=lambda c: (-c["score"], c["ecart_jours"], c["releve"]["date_operation"])
    )

    rel_pris: set[int] = set()
    tiers_pris: set[int] = set()
    suggestions: list[dict] = []

    for cand in candidats:
        id_r = cand["releve"]["id"]
        id_mt = cand["id_mouvement_tiers"]
        if id_r not in rel_pris and id_mt not in tiers_pris:
            rel_pris.add(id_r)
            tiers_pris.add(id_mt)
            suggestions.append(cand)

    return suggestions


def _valider_suggestion_tiers(
    id_compte_banque: int,
    annee: int,
    sug: dict,
) -> tuple[bool, str, str | None]:
    """Crée l'écriture de règlement (512 <-> 4xxxx), lettre le tiers et rapproche la banque."""
    if exercice_est_cloture(annee):
        return False, f"Action impossible : l'exercice {annee} est clôturé.", None

    lr = sug["releve"]
    ec = sug["tiers_mvt"]
    cpt_banque = str(sug["compte_banque_compta"]).strip()
    cpt_tiers = str(ec["id_tiers"]).strip()
    montant_signe = arrondir_montant(sug["montant"])
    montant_abs = abs(montant_signe)

    lib_reglement = f"Règlement {ec['nom']} ({ec['libelle_op']})"[:80]
    ok_op, msg_op, id_op = creer_operation_vide(
        annee, lr["date_operation"], lib_reglement
    )
    if not ok_op or id_op is None:
        return False, msg_op, None

    if montant_signe > 0:
        lignes = [
            [cpt_banque, montant_abs, 0.0, "", None],
            [cpt_tiers, 0.0, montant_abs, "", None],
        ]
    else:
        lignes = [
            [cpt_tiers, montant_abs, 0.0, "", None],
            [cpt_banque, 0.0, montant_abs, "", None],
        ]

    ok_mvts, msg_mvts = enregistrer_mouvements_operation(id_op, lignes)
    if not ok_mvts:
        supprimer_operation_et_mouvements(id_op, historiser=False)
        return False, msg_mvts, None

    mvts_crees = obtenir_mouvements_operation(id_op)
    id_mvt_banque = next(
        (m[4] for m in mvts_crees if str(m[0]).strip() == cpt_banque), None
    )
    id_mvt_tiers_regl = next(
        (m[4] for m in mvts_crees if str(m[0]).strip() == cpt_tiers), None
    )
    if id_mvt_banque is None or id_mvt_tiers_regl is None:
        supprimer_operation_et_mouvements(id_op, historiser=False)
        return False, "Erreur interne : mouvements de règlement introuvables.", None

    mp_detecte = _detecter_moyen_ofx(lr)
    if mp_detecte:
        definir_moyen_paiement_mouvement(id_mvt_banque, mp_detecte)

    ok_let, msg_let = lettrer_mouvements_manuellement(
        cpt_tiers, [ec["id_mouvement"], id_mvt_tiers_regl]
    )
    if not ok_let:
        supprimer_operation_et_mouvements(id_op, historiser=False)
        return False, f"Échec du lettrage automatique : {msg_let}", None

    ok_rap, msg_rap, code_lot = valider_rapprochement(
        id_compte_banque=id_compte_banque,
        ids_releve=[lr["id"]],
        ids_mouvements=[id_mvt_banque],
        type_rapprochement="AUTO",
        annee=annee,
    )
    if not ok_rap:
        supprimer_operation_et_mouvements(id_op, historiser=False)
        return False, msg_rap, None

    return True, f"Règlement + lettrage + lot {code_lot} validés.", code_lot


def suggerer_rapprochements_abonnements(
    id_compte_banque: int,
    annee: int,
    tolerance_jours: int = 30,
    score_minimum: int = 55,
    ids_releve_exclus: set[int] | None = None,
    ids_echeances_exclus: set[int] | None = None,
) -> list[dict]:
    """Passe 4 : associe les lignes du relevé restantes aux échéances d'abonnements A_VENIR.

    Permet de comptabiliser et rapprocher par anticipation une échéance mensuelle
    dont le prélèvement/virement est déjà arrivé sur le relevé bancaire.
    """
    compte_banque = obtenir_compte_bancaire(id_compte_banque)
    if not compte_banque:
        return []

    comptes_rattaches = {
        str(c).strip() for c in (compte_banque.get("comptes_rattaches") or [])
    }
    if not comptes_rattaches:
        return []

    rel_exclus = set(ids_releve_exclus or set())
    ech_exclus = set(ids_echeances_exclus or set())

    lignes_rel = [
        l
        for l in lister_lignes_releve_exercice(
            id_compte_banque, annee, uniquement_non_rapprochees=True
        )
        if l["id"] not in rel_exclus
    ]
    if not lignes_rel:
        return []

    echeances_brutes = [
        e
        for e in lister_echeances_a_venir_exercice(annee)
        if int(e["id_echeance"]) not in ech_exclus
    ]
    if not echeances_brutes:
        return []

    echeances_preparees: list[dict] = []
    for e in echeances_brutes:
        mnt = arrondir_montant(e["montant"])
        if mnt <= 0:
            continue

        lignes_ech = obtenir_lignes_echeance(int(e["id_echeance"]))
        lignes_actives = [
            l for l in lignes_ech if arrondir_montant(l["debit"]) > 0 or arrondir_montant(l["credit"]) > 0
        ]
        lignes_bq = [
            l for l in lignes_actives if str(l["id_compte"]).strip() in comptes_rattaches
        ]
        if len(lignes_bq) != 1:
            continue

        l_bq = lignes_bq[0]
        cpt_banque_utilise = str(l_bq["id_compte"]).strip()
        montant_attendu = arrondir_montant(
            arrondir_montant(l_bq["debit"]) - arrondir_montant(l_bq["credit"])
        )
        if abs(montant_attendu) < 0.01:
            continue

        autres_cpts = [
            str(l["id_compte"]).strip() for l in lignes_actives if l is not l_bq
        ]
        cpt_contrepartie = (
            autres_cpts[0] if len(autres_cpts) == 1 else f"MULTI ({len(autres_cpts)}L)"
        )

        echeances_preparees.append(
            {
                "ech": e,
                "montant_attendu": montant_attendu,
                "compte_banque_compta": cpt_banque_utilise,
                "compte_contrepartie": cpt_contrepartie,
            }
        )

    if not echeances_preparees:
        return []

    candidats: list[dict] = []
    for lr in lignes_rel:
        m_rel = arrondir_montant(lr["montant"])
        if abs(m_rel) < 0.01:
            continue

        compatibles = []
        for item in echeances_preparees:
            if not sont_equilibres(m_rel, item["montant_attendu"]):
                continue
            ecart_j = _ecart_jours(lr["date_operation"], item["ech"]["date_echeance"])
            if ecart_j is not None and ecart_j <= tolerance_jours:
                compatibles.append((item, ecart_j))

        if not compatibles:
            continue

        bonus_unique = 5.0 if len(compatibles) == 1 else 0.0

        for item, ecart_j in compatibles:
            e = item["ech"]
            pts_date = 25.0 * max(
                0.0, 1.0 - (ecart_j / max(1, tolerance_jours + 1))
            )
            sim_abo = calculer_similarite_libelles(
                lr["libelle"], e.get("libelle_abonnement") or ""
            )
            sim_ech = calculer_similarite_libelles(lr["libelle"], e["libelle"])
            sim_lib = max(sim_abo, sim_ech)
            pts_lib = 20.0 * sim_lib
            bonus_mp = _calculer_bonus_moyen_paiement(lr, e.get("moyen_paiement"))

            score = max(
                0,
                min(
                    100,
                    int(round(50.0 + pts_date + pts_lib + bonus_unique + bonus_mp)),
                ),
            )

            if score >= score_minimum:
                candidats.append(
                    {
                        "mode": "ABO",
                        "score": score,
                        "ecart_jours": ecart_j,
                        "similarite_libelle": round(sim_lib * 100),
                        "montant": m_rel,
                        "releve": lr,
                        "echeance_abo": e,
                        "id_echeance": int(e["id_echeance"]),
                        "compte_banque_compta": item["compte_banque_compta"],
                        "comptas": [
                            {
                                "id_compte": item["compte_contrepartie"],
                                "date_op": e["date_echeance"],
                                "libelle_op": e["libelle"],
                                "montant_banque": item["montant_attendu"],
                            }
                        ],
                        "ids_releve": [lr["id"]],
                        "ids_mouvements": [],
                    }
                )

    candidats.sort(
        key=lambda c: (-c["score"], c["ecart_jours"], c["releve"]["date_operation"])
    )

    rel_pris: set[int] = set()
    ech_pris: set[int] = set()
    suggestions: list[dict] = []

    for cand in candidats:
        id_r = cand["releve"]["id"]
        id_e = cand["id_echeance"]
        if id_r not in rel_pris and id_e not in ech_pris:
            rel_pris.add(id_r)
            ech_pris.add(id_e)
            suggestions.append(cand)

    return suggestions


def _valider_suggestion_abonnement(
    id_compte_banque: int,
    annee: int,
    sug: dict,
) -> tuple[bool, str, str | None]:
    """Comptabilise l'échéance d'abonnement à la date du relevé et rapproche la banque."""
    if exercice_est_cloture(annee):
        return False, f"Action impossible : l'exercice {annee} est clôturé.", None

    lr = sug["releve"]
    cpt_banque = str(sug["compte_banque_compta"]).strip()

    ok_cpt, msg_cpt, id_op = comptabiliser_echeance(
        sug["id_echeance"], date_effective=lr["date_operation"]
    )
    if not ok_cpt or id_op is None:
        return False, msg_cpt, None

    mvts_crees = obtenir_mouvements_operation(id_op)
    id_mvt_banque = next(
        (int(m[4]) for m in mvts_crees if str(m[0]).strip() == cpt_banque), None
    )
    if id_mvt_banque is None:
        supprimer_operation_et_mouvements(id_op, historiser=False)
        return False, "Erreur interne : mouvement bancaire d'abonnement introuvable.", None

    ok_rap, msg_rap, code_lot = valider_rapprochement(
        id_compte_banque=id_compte_banque,
        ids_releve=[lr["id"]],
        ids_mouvements=[id_mvt_banque],
        type_rapprochement="AUTO",
        annee=annee,
    )
    if not ok_rap:
        supprimer_operation_et_mouvements(id_op, historiser=False)
        return False, msg_rap, None

    return True, f"Abonnement comptabilisé + lot {code_lot} validé.", code_lot


def suggerer_rapprochements_virements_internes(
    id_compte_banque: int, annee: int
) -> list[dict]:
    """Passe 5 (INTERNE) : détecte les pièces de virement interne entre comptes liés à la même banque.

    Exemple : 51240 (Débit +150 €) / 51210 (Crédit -150 €) sur la même pièce `id_op`
    quand 51210 et 51240 sont tous deux rattachés au même compte bancaire.
    Ces mouvements s'annulent à 0,00 € hors relevé OFX et peuvent être émargés en 1 clic.
    """
    mouvements = lister_mouvements_comptables_banque(
        id_compte_banque, annee, uniquement_non_rapproches=True
    )
    par_op: dict[int, list[dict]] = {}
    for mv in mouvements:
        id_op = int(mv["id_op"])
        par_op.setdefault(id_op, []).append(mv)

    suggestions: list[dict] = []
    for id_op, grp in sorted(par_op.items()):
        if len(grp) < 2:
            continue
        somme = sommer_montants(m["montant_banque"] for m in grp)
        if not sont_equilibres(0.0, somme):
            continue
        c0 = grp[0]
        comptes_str = " / ".join(
            f"{m['id_compte']}({m['montant_banque']:+.2f})" for m in grp
        )
        suggestions.append(
            {
                "mode": "INT",
                "score": 100,
                "ids_releve": [],
                "ids_mouvements": [int(m["id_mouvement"]) for m in grp],
                "montant": 0.0,
                "releve": {
                    "date_operation": c0["date_op"],
                    "libelle": f"Virement interne hors OFX ({comptes_str})",
                },
                "comptas": grp,
                "ecart_jours": 0,
                "id_op": id_op,
            }
        )
    return suggestions


def valider_suggestions_auto(
    id_compte_banque: int,
    annee: int,
    suggestions_selectionnees: list[dict],
) -> tuple[bool, str, int]:
    """Valide une liste de propositions (1-1, 1-N, TIERS ou ABO) avec le statut 'AUTO'."""
    if not suggestions_selectionnees:
        return False, "Aucune suggestion sélectionnée.", 0

    nb_valides = 0
    dernier_message = ""

    for sug in suggestions_selectionnees:
        if sug.get("mode") == "TIERS":
            ok, msg, code_lot = _valider_suggestion_tiers(
                id_compte_banque=id_compte_banque,
                annee=annee,
                sug=sug,
            )
        elif sug.get("mode") == "ABO":
            ok, msg, code_lot = _valider_suggestion_abonnement(
                id_compte_banque=id_compte_banque,
                annee=annee,
                sug=sug,
            )
        else:
            ok, msg, code_lot = valider_rapprochement(
                id_compte_banque=id_compte_banque,
                ids_releve=sug["ids_releve"],
                ids_mouvements=sug["ids_mouvements"],
                type_rapprochement="AUTO",
                annee=annee,
            )
        if ok:
            nb_valides += 1
            dernier_message = f"Dernier lot : {code_lot}"
        else:
            dernier_message = msg

    if nb_valides == 0:
        return False, dernier_message or "Échec du rapprochement automatique.", 0

    return (
        True,
        f"{nb_valides} lot(s) rapproché(s) automatiquement ({dernier_message}).",
        nb_valides,
    )


# === FIN MORCEAU 2/2 : PASSES 2 (1 <-> N), 3 (TIERS) & VALIDATION ===
