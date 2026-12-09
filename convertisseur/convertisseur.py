# === DÉBUT MORCEAU 1/4 : IMPORTS, LOG & VALIDATEURS MONTANTS / DATES ===
#!/usr/bin/env python3
import csv
import os
import re
import sys
from datetime import datetime


def ecrire_log(lignes_log: list, message: str):
    """Ajoute une entrée horodatée au journal de conversion."""
    horodatage = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lignes_log.append(f"[{horodatage}] {message}")


def sauvegarder_fichier_log(fichier_destination: str, lignes_log: list) -> str:
    """Écrit le fichier de log à côté du fichier pivot généré."""
    dossier_dest = os.path.dirname(os.path.abspath(fichier_destination))
    os.makedirs(dossier_dest, exist_ok=True)
    nom_log = f"conversion_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    chemin_log = os.path.join(dossier_dest, nom_log)

    with open(chemin_log, mode="w", encoding="utf-8") as f_log:
        f_log.write("\n".join(lignes_log) + "\n")

    return chemin_log


def nettoyer_texte_ligne(valeur_str: str) -> str:
    """Supprime tous les retours à la ligne et normalise les espaces multiples."""
    if not valeur_str:
        return ""
    return " ".join(str(valeur_str).replace("\r", " ").replace("\n", " ").split())


def nettoyer_montant(valeur_str: str, num_ligne: int, colonne: str) -> float:
    """Extrait la valeur numérique brute d'une chaîne."""
    if valeur_str is None:
        return 0.0
    clean = (
        valeur_str.replace(" ", "")
        .replace("\xa0", "")
        .replace("\u202f", "")
        .replace("€", "")
        .replace(",", ".")
        .strip()
    )
    if clean == "":
        return 0.0
    try:
        return round(float(clean), 2)
    except ValueError:
        raise ValueError(
            f"Ligne {num_ligne} : montant {colonne} non numérique ('{valeur_str}')."
        )


def parser_et_formater_date(date_str: str, num_ligne: int) -> str:
    """Valide une date calendaire et la formate en 'JJMMAAAA'."""
    date_clean = nettoyer_texte_ligne(date_str)
    if not date_clean:
        raise ValueError(f"Ligne {num_ligne} : date manquante.")

    elements = re.findall(r"\d+", date_clean)
    if len(elements) != 3:
        raise ValueError(f"Ligne {num_ligne} : format de date invalide ('{date_str}').")

    jour = int(elements[0])
    mois = int(elements[1])
    annee_brute = elements[2]

    if len(annee_brute) == 2:
        annee = int("20" + annee_brute)
    elif len(annee_brute) == 4:
        annee = int(annee_brute)
    else:
        raise ValueError(
            f"Ligne {num_ligne} : année invalide dans la date ('{date_str}')."
        )

    try:
        dt = datetime(annee, mois, jour)
    except ValueError:
        raise ValueError(
            f"Ligne {num_ligne} : date calendaire inexistante ('{date_str}')."
        )

    return dt.strftime("%d%m%Y")


# === FIN MORCEAU 1/4 : IMPORTS, LOG & VALIDATEURS MONTANTS / DATES ===


# === DÉBUT MORCEAU 2/4 : INITIALISATION & LECTURE DU FICHIER SOURCE ===
def convertir_ancienne_compta(
    fichier_source: str,
    fichier_destination: str,
    masse_attendue: float,
    mode_tolerant: bool = False,
):
    """Analyse, regroupe par CODE, ignore les lignes vides/négatives et génère un log."""
    if not os.path.exists(fichier_source):
        print(f"❌ Erreur : Le fichier source '{fichier_source}' est introuvable.")
        sys.exit(1)

    lignes_log = []
    ecrire_log(lignes_log, "=== DÉBUT DE LA CONVERSION COMPTABLE ===")
    ecrire_log(lignes_log, f"Fichier source      : {fichier_source}")
    ecrire_log(lignes_log, f"Fichier destination : {fichier_destination}")
    ecrire_log(
        lignes_log,
        f"Stratégie           : {'TOLÉRANT' if mode_tolerant else 'STRICT (Tout ou rien)'}",
    )
    ecrire_log(lignes_log, f"Masse attendue      : {masse_attendue:.2f} €")

    pieces_comptables = {}
    pieces_invalides = set()
    nb_lignes_ignorees = 0
    nb_lignes_erreur = 0

    print("\n⏳ Étape 1 : Lecture et traitement analytique du fichier source...")

    with open(fichier_source, mode="r", encoding="utf-8-sig", newline="") as f_in:
        premier_bloc = f_in.read(2048)
        separateur = "\t" if "\t" in premier_bloc else ";"
        f_in.seek(0)

        reader = csv.DictReader(f_in, delimiter=separateur)
        en_tetes_requis = [
            "DATE",
            "N° CPT",
            "COMMENTAIRES",
            "DEBIT",
            "CREDIT",
            "CODE",
        ]
        if not reader.fieldnames:
            ecrire_log(
                lignes_log, "ERREUR CRITIQUE : Fichier source vide ou sans en-tête."
            )
            chemin_log = sauvegarder_fichier_log(fichier_destination, lignes_log)
            print(
                f"❌ Erreur : Le fichier source est vide ou sans en-tête. Log : {chemin_log}"
            )
            sys.exit(1)

        for col in en_tetes_requis:
            if col not in reader.fieldnames:
                msg = f"Colonne obligatoire '{col}' manquante dans l'en-tête."
                ecrire_log(lignes_log, f"ERREUR CRITIQUE : {msg}")
                chemin_log = sauvegarder_fichier_log(fichier_destination, lignes_log)
                print(f"❌ Erreur : {msg} Log : {chemin_log}")
                sys.exit(1)

        for idx, ligne in enumerate(reader):
            num_ligne = idx + 2
            code_piece = nettoyer_texte_ligne(ligne.get("CODE"))
            compte_ancien = nettoyer_texte_ligne(ligne.get("N° CPT"))

            # 0. Détection explicite des lignes formules vides LibreOffice Calc (ex: ;;;;;1899-12-0000)
            if code_piece.startswith("1899-12") and not compte_ancien:
                nb_lignes_ignorees += 1
                ecrire_log(
                    lignes_log,
                    f"IGNORÉE (Ligne {num_ligne}) : Ligne formule vide Calc ('{code_piece}').",
                )
                continue

            # 1. Lecture des montants en premier pour ignorer les lignes modèles sans montant
            try:
                debit = nettoyer_montant(ligne.get("DEBIT"), num_ligne, "DEBIT")
                credit = nettoyer_montant(ligne.get("CREDIT"), num_ligne, "CREDIT")
            except ValueError as err:
                ecrire_log(lignes_log, f"ERREUR : {err}")
                if not mode_tolerant:
                    chemin_log = sauvegarder_fichier_log(
                        fichier_destination, lignes_log
                    )
                    print(f"❌ {err} Conversion interrompue. Log : {chemin_log}")
                    sys.exit(1)
                print(f"⚠️  {err} Pièce '{code_piece}' écartée.")
                if code_piece:
                    pieces_invalides.add(code_piece)
                nb_lignes_erreur += 1
                continue

            # 2. Règle métier : les lignes vides (0.00) ou négatives (< 0) sont ignorées
            if debit < 0 or credit < 0:
                nb_lignes_ignorees += 1
                ecrire_log(
                    lignes_log,
                    f"IGNORÉE (Ligne {num_ligne} | Pièce '{code_piece}' | Compte '{compte_ancien}') : "
                    f"Montant négatif détecté (Débit={debit:.2f}, Crédit={credit:.2f}).",
                )
                continue

            if debit == 0 and credit == 0:
                nb_lignes_ignorees += 1
                ecrire_log(
                    lignes_log,
                    f"IGNORÉE (Ligne {num_ligne} | Pièce '{code_piece}' | Compte '{compte_ancien}') : "
                    f"Ligne sans montant (Débit=0.00, Crédit=0.00).",
                )
                continue

            # 3. Contrôle des identifiants obligatoires uniquement sur les lignes actives
            if not code_piece or not compte_ancien or code_piece.startswith("1899-12"):
                msg = f"Ligne {num_ligne} : CODE ('{code_piece}') ou N° CPT ('{compte_ancien}') invalide/manquant sur une ligne avec montant."
                ecrire_log(lignes_log, f"ERREUR : {msg}")
                if not mode_tolerant:
                    chemin_log = sauvegarder_fichier_log(
                        fichier_destination, lignes_log
                    )
                    print(f"❌ {msg} Conversion interrompue. Log : {chemin_log}")
                    sys.exit(1)
                print(f"⚠️  {msg} Ligne écartée.")
                nb_lignes_erreur += 1
                if code_piece:
                    pieces_invalides.add(code_piece)
                continue

            # 4. Validation calendaire de la date
            try:
                date_formatee = parser_et_formater_date(ligne.get("DATE"), num_ligne)
            except ValueError as err:
                ecrire_log(lignes_log, f"ERREUR : {err}")
                if not mode_tolerant:
                    chemin_log = sauvegarder_fichier_log(
                        fichier_destination, lignes_log
                    )
                    print(f"❌ {err} Conversion interrompue. Log : {chemin_log}")
                    sys.exit(1)
                print(f"⚠️  {err} Pièce '{code_piece}' écartée.")
                pieces_invalides.add(code_piece)
                nb_lignes_erreur += 1
                continue

            # 5. Nettoyage strict des retours à la ligne et espaces multiples dans le commentaire
            commentaire = nettoyer_texte_ligne(ligne.get("COMMENTAIRES"))

            if code_piece not in pieces_comptables:
                pieces_comptables[code_piece] = {
                    "dates": [],
                    "commentaires": [],
                    "mouvements": [],
                }

            pieces_comptables[code_piece]["dates"].append(date_formatee)
            if commentaire:
                pieces_comptables[code_piece]["commentaires"].append(commentaire)

            pieces_comptables[code_piece]["mouvements"].append(
                {
                    "compte_ancien": compte_ancien,
                    "debit": debit,
                    "credit": credit,
                    "ligne_originale": num_ligne,
                }
            )
    # === FIN MORCEAU 2/4 : INITIALISATION & LECTURE DU FICHIER SOURCE ===

    # === DÉBUT MORCEAU 3/4 : VALIDATION DES ÉQUILIBRES & ÉCRITURE PIVOT ===
    print(f"ℹ️  {len(pieces_comptables)} pièces retenues après filtrage.")
    print(f"ℹ️  {nb_lignes_ignorees} ligne(s) vide(s) ou négative(s) ignorée(s).")
    print("⏳ Étape 2 : Validation des équilibres et écriture du fichier pivot...")

    nb_ecritures_valides = 0
    nb_ecritures_rejetees = len(pieces_invalides)
    total_debit_genere = 0.0
    flux_lignes_buffer = []

    for code_piece, donnees in pieces_comptables.items():
        if code_piece in pieces_invalides:
            continue

        if not donnees["mouvements"]:
            nb_ecritures_rejetees += 1
            ecrire_log(
                lignes_log,
                f"PIÈCE REJETÉE '{code_piece}' : Aucun mouvement valide restant après filtrage.",
            )
            continue

        date_finale = donnees["dates"][0]
        libelle_final = (
            nettoyer_texte_ligne(donnees["commentaires"][0])
            if donnees["commentaires"]
            else f"Transaction {code_piece}"
        )

        total_debit_piece = round(sum(m["debit"] for m in donnees["mouvements"]), 2)
        total_credit_piece = round(sum(m["credit"] for m in donnees["mouvements"]), 2)

        if abs(total_debit_piece - total_credit_piece) >= 0.001:
            ecart = total_debit_piece - total_credit_piece
            msg = f"Pièce '{code_piece}' déséquilibrée (Débit={total_debit_piece:.2f}, Crédit={total_credit_piece:.2f}, Écart={ecart:.2f} €)."
            print(f"⚠️  {msg}")
            ecrire_log(lignes_log, f"PIÈCE REJETÉE : {msg}")
            nb_ecritures_rejetees += 1
            if not mode_tolerant:
                chemin_log = sauvegarder_fichier_log(fichier_destination, lignes_log)
                print(
                    f"❌ Mode 'Tout ou rien' actif : Conversion interrompue. Log : {chemin_log}"
                )
                sys.exit(1)
            continue

        for m in donnees["mouvements"]:
            if m["debit"] <= 0 and m["credit"] <= 0:
                continue
            flux_lignes_buffer.append(
                {
                    "CODE_PIECE": nettoyer_texte_ligne(code_piece),
                    "DATE_JJMMAAAA": date_finale,
                    "LIBELLE_OP": libelle_final,
                    "COMPTE_ANCIEN": nettoyer_texte_ligne(m["compte_ancien"]),
                    "DEBIT": f"{m['debit']:.2f}",
                    "CREDIT": f"{m['credit']:.2f}",
                }
            )
            total_debit_genere = round(total_debit_genere + m["debit"], 2)

        nb_ecritures_valides += 1

    print("\n🔍 Étape 3 : Contrôle de la Masse des Imputations...")
    print(f"   - Masse saisie (Attendue)  : {masse_attendue:.2f} €")
    print(f"   - Masse calculée (Validée) : {total_debit_genere:.2f} €")

    ecart_masse = abs(total_debit_genere - masse_attendue)
    ecrire_log(
        lignes_log,
        f"Masse calculée      : {total_debit_genere:.2f} € (Écart : {ecart_masse:.2f} €)",
    )

    if ecart_masse >= 0.001:
        print(f"\n⚠️  ÉCART DE MASSE DÉTECTÉ : {ecart_masse:.2f} €")
        ecrire_log(
            lignes_log, f"ALERTE : Écart de masse détecté ({ecart_masse:.2f} €)."
        )
        if not mode_tolerant:
            chemin_log = sauvegarder_fichier_log(fichier_destination, lignes_log)
            print(
                f"❌ Mode 'Tout ou rien' actif : Le fichier pivot ne sera pas généré. Log : {chemin_log}"
            )
            sys.exit(1)
        print(
            "ℹ️  Mode 'Tolérant' actif : Génération forcée des écritures valides malgré l'écart."
        )

    with open(fichier_destination, mode="w", encoding="utf-8", newline="") as f_out:
        colonnes_sortie = [
            "CODE_PIECE",
            "DATE_JJMMAAAA",
            "LIBELLE_OP",
            "COMPTE_ANCIEN",
            "DEBIT",
            "CREDIT",
        ]
        writer = csv.DictWriter(f_out, fieldnames=colonnes_sortie, delimiter=";")
        writer.writeheader()
        writer.writerows(flux_lignes_buffer)

    ecrire_log(
        lignes_log,
        f"BILAN : {nb_ecritures_valides} pièces validées | {nb_ecritures_rejetees} pièces rejetées | "
        f"{nb_lignes_ignorees} lignes ignorées (vides/négatives) | {nb_lignes_erreur} lignes en erreur.",
    )
    ecrire_log(lignes_log, "=== FIN DE LA CONVERSION COMPTABLE ===")
    chemin_log = sauvegarder_fichier_log(fichier_destination, lignes_log)

    print(
        f"\n✅ TRAITEMENT TERMINÉ ({'MODE TOLÉRANT' if mode_tolerant else 'MODE STRICT'})"
    )
    print(
        f"   - Pièces validées : {nb_ecritures_valides} / Rejetées : {nb_ecritures_rejetees}"
    )
    print(
        f"   - Lignes ignorées (vides/négatives) : {nb_lignes_ignorees} / Lignes en erreur : {nb_lignes_erreur}"
    )
    print(f"📁 Fichier pivot disponible : {fichier_destination}")
    print(f"📝 Journal de log généré    : {chemin_log}")


# === FIN MORCEAU 3/4 : VALIDATION DES ÉQUILIBRES & ÉCRITURE PIVOT ===

# === DÉBUT MORCEAU 4/4 : POINT D'ENTRÉE CLI ===
if __name__ == "__main__":
    fichier_in = "ancienne_compta.csv"
    fichier_out = "nouvelle_compta_pivot.csv"

    if len(sys.argv) == 3:
        fichier_in = sys.argv[1]
        fichier_out = sys.argv[2]
    elif len(sys.argv) not in (1, 3):
        print("Usage : python convertisseur.py [fichier_source.csv fichier_sortie.csv]")
        sys.exit(1)

    print("====================================================")
    print("CONVERTISSEUR COMPTABLE INTERNE - GESTION DES ERREURS")
    print("====================================================")

    print("Choisissez la stratégie de conversion en cas d'erreur :")
    print("  [1] Tout ou rien (Sûr - Bloque le fichier au moindre écart)")
    print("  [2] Convertir ce que l'on peut (Tolérant - Saute les erreurs)")
    choix = input("Votre choix [1 ou 2] : ").strip()
    mode_tolerant = choix == "2"

    try:
        saisie = input("\nEntrez le MONTANT TOTAL ATTENDU (Somme des Débits) : ")
        montant_attendu = float(
            saisie.replace(" ", "").replace(",", ".").replace("€", "")
        )
    except ValueError:
        print("❌ Saisie invalide. Vous devez entrer un nombre valide.")
        sys.exit(1)

    convertir_ancienne_compta(fichier_in, fichier_out, montant_attendu, mode_tolerant)
# === FIN MORCEAU 4/4 : POINT D'ENTRÉE CLI ===
