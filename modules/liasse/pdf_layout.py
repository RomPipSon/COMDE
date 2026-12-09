# ==============================================================================
# FICHIER : modules/liasse/pdf_layout.py
# RÔLE    : Moteur de mise en page dynamique PDF (coordonnées mm, curseur Y,
#           en-têtes/pieds de page, pagination Page X/Y, TableBuilder multi-pages
#           avec répétition d'en-têtes, widgets KPI, barres budget & badges).
# ==============================================================================
from __future__ import annotations

from decimal import Decimal
from typing import Any

from modules.liasse.pdf_core import (
    PDFDocument,
    PDFPage,
    decouper_texte_lignes,
    largeur_texte_mm,
)
from utils.montants import arrondir_decimal

# Palette sobre et lisible pour impression et consultation écran
COULEUR_PRIMAIRE = (0.11, 0.24, 0.42)      # Bleu marine institutionnel
COULEUR_SECONDAIRE = (0.20, 0.38, 0.58)    # Bleu acier
COULEUR_TEXTE = (0.12, 0.13, 0.16)         # Gris anthracite foncé
COULEUR_TEXTE_DISCRET = (0.42, 0.45, 0.50) # Gris moyen
COULEUR_FOND_ENTETE = (0.14, 0.27, 0.45)   # Fond en-tête tableau
COULEUR_FOND_ZEBRA = (0.96, 0.97, 0.99)    # Alternance lignes
COULEUR_FOND_SECTION = (0.89, 0.93, 0.97)  # Bandeau section interne
COULEUR_FOND_SOUS_TOTAL = (0.93, 0.94, 0.96)
COULEUR_FOND_TOTAL = (0.85, 0.90, 0.96)
COULEUR_BORDURE = (0.78, 0.81, 0.85)
COULEUR_VERT = (0.10, 0.49, 0.24)
COULEUR_VERT_FOND = (0.89, 0.96, 0.91)
COULEUR_ROUGE = (0.73, 0.14, 0.14)
COULEUR_ROUGE_FOND = (0.98, 0.90, 0.90)
COULEUR_ORANGE = (0.76, 0.45, 0.05)
COULEUR_ORANGE_FOND = (0.99, 0.95, 0.87)
COULEUR_BLEU_BARRE = (0.18, 0.47, 0.76)
COULEUR_BLANC = (1.0, 1.0, 1.0)


def formater_euros(valeur: float | Decimal | int | None, signe: bool = False) -> str:
    """Formate un montant en euros à la française (ex. 1 234,56 €)."""
    if valeur is None:
        return "-"
    d = arrondir_decimal(valeur)
    prefixe = "+" if (signe and d > Decimal("0.00")) else ""
    brut = f"{d:,.2f}".replace(",", " ").replace(".", ",")
    return f"{prefixe}{brut} €"


def formater_pct(valeur: float | Decimal | None, decimales: int = 1) -> str:
    """Formate un pourcentage (ex. 42,5 %)."""
    if valeur is None:
        return "N/A"
    v = float(valeur)
    return f"{v:.{decimales}f} %".replace(".", ",")


class LiasseLayout:
    """Moteur de mise en page haut niveau pilotant un PDFDocument."""

    def __init__(
        self,
        titre_doc: str,
        sous_titre_entete: str,
        pied_gauche: str,
        filigrane: str | None = None,
        marge_g: float = 13.0,
        marge_d: float = 13.0,
        marge_h: float = 20.0,
        marge_b: float = 16.0,
    ):
        self.doc = PDFDocument(titre=titre_doc, sujet=sous_titre_entete)
        self.titre_doc = titre_doc
        self.sous_titre_entete = sous_titre_entete
        self.pied_gauche = pied_gauche
        self.filigrane = filigrane
        self.marge_g = marge_g
        self.marge_d = marge_d
        self.marge_h = marge_h
        self.marge_b = marge_b
        self.page: PDFPage | None = None
        self.y_mm: float = marge_h

    @property
    def largeur_utile(self) -> float:
        """Largeur imprimable en mm de la page courante."""
        assert self.page is not None
        return self.page.largeur_mm - self.marge_g - self.marge_d

    @property
    def limite_basse(self) -> float:
        """Ordonnée Y maximale avant saut de page automatique."""
        assert self.page is not None
        return self.page.hauteur_mm - self.marge_b

    def nouvelle_page(
        self, paysage: bool | None = None, afficher_entete: bool = True
    ) -> PDFPage:
        """Crée une nouvelle page (conserve l'orientation courante si paysage=None)."""
        if paysage is None:
            paysage = self.page.paysage if self.page is not None else False
        self.page = self.doc.nouvelle_page(paysage=paysage)
        if self.filigrane:
            self.page.dessiner_filigrane(self.filigrane)
        if afficher_entete:
            self._dessiner_entete_page(self.page)
        self.y_mm = self.marge_h
        return self.page

    def _dessiner_entete_page(self, page: PDFPage) -> None:
        """Dessine l'en-tête récurrent en haut de page."""
        x_g = self.marge_g
        x_d = page.largeur_mm - self.marge_d
        page.dessiner_texte(
            x_g,
            11.0,
            self.titre_doc,
            police="HB",
            taille_pt=8.5,
            couleur=COULEUR_PRIMAIRE,
            couche="fg",
        )
        page.dessiner_texte(
            x_d,
            11.0,
            self.sous_titre_entete,
            police="H",
            taille_pt=8.0,
            couleur=COULEUR_TEXTE_DISCRET,
            align="right",
            couche="fg",
        )
        page.dessiner_ligne(
            x_g,
            13.5,
            x_d,
            13.5,
            couleur=COULEUR_PRIMAIRE,
            epaisseur_pt=0.8,
            couche="fg",
        )

    def verifier_espace(self, hauteur_mm: float, paysage: bool | None = None) -> bool:
        """Déclenche un saut de page si l'espace restant est insuffisant."""
        if self.page is None:
            self.nouvelle_page(paysage=paysage if paysage is not None else False)
            return True
        if paysage is not None and self.page.paysage != paysage:
            self.nouvelle_page(paysage=paysage)
            return True
        if self.y_mm + hauteur_mm > self.limite_basse:
            self.nouvelle_page(paysage=self.page.paysage)
            return True
        return False

    def espacer(self, mm: float) -> None:
        """Ajoute un espacement vertical."""
        self.y_mm += mm

    def ajouter_titre_section(
        self,
        titre: str,
        sous_titre: str = "",
        nouvelle_page: bool = False,
        paysage: bool = False,
        signet: bool = True,
    ) -> None:
        """Affiche un bandeau de titre de section et crée un signet PDF."""
        if nouvelle_page or self.page is None or self.page.paysage != paysage:
            self.nouvelle_page(paysage=paysage)
        else:
            self.verifier_espace(20.0)

        assert self.page is not None
        if signet:
            self.doc.ajouter_signet(titre, len(self.doc.pages) - 1, y_mm=self.y_mm)

        h_bandeau = 7.5
        self.page.dessiner_rectangle(
            self.marge_g,
            self.y_mm,
            self.largeur_utile,
            h_bandeau,
            remplissage=COULEUR_PRIMAIRE,
        )
        self.page.dessiner_texte(
            self.marge_g + 3.0,
            self.y_mm + 5.2,
            titre,
            police="HB",
            taille_pt=10.5,
            couleur=COULEUR_BLANC,
        )
        self.y_mm += h_bandeau + 2.0

        if sous_titre:
            lignes = decouper_texte_lignes(
                sous_titre, self.largeur_utile, police="HI", taille_pt=8.0
            )
            for lg in lignes:
                self.page.dessiner_texte(
                    self.marge_g,
                    self.y_mm + 3.0,
                    lg,
                    police="HI",
                    taille_pt=8.0,
                    couleur=COULEUR_TEXTE_DISCRET,
                )
                self.y_mm += 3.8
            self.y_mm += 1.5

    def ajouter_sous_titre(self, texte: str) -> None:
        """Affiche un sous-titre discret avant un sous-tableau."""
        self.verifier_espace(10.0)
        assert self.page is not None
        self.page.dessiner_texte(
            self.marge_g,
            self.y_mm + 4.0,
            texte,
            police="HB",
            taille_pt=9.2,
            couleur=COULEUR_SECONDAIRE,
        )
        self.page.dessiner_ligne(
            self.marge_g,
            self.y_mm + 5.3,
            self.marge_g + self.largeur_utile,
            self.y_mm + 5.3,
            couleur=COULEUR_BORDURE,
            epaisseur_pt=0.5,
        )
        self.y_mm += 7.5

    def ajouter_paragraphe(
        self,
        texte: str,
        police: str = "H",
        taille_pt: float = 8.5,
        couleur: tuple[float, float, float] = COULEUR_TEXTE,
    ) -> None:
        """Écrit un bloc de texte multi-lignes."""
        if self.page is None:
            self.nouvelle_page()
        lignes = decouper_texte_lignes(texte, self.largeur_utile, police=police, taille_pt=taille_pt)
        interligne = max(3.8, taille_pt * 0.45)
        for lg in lignes:
            self.verifier_espace(interligne + 1.0)
            assert self.page is not None
            self.page.dessiner_texte(
                self.marge_g,
                self.y_mm + interligne - 0.8,
                lg,
                police=police,
                taille_pt=taille_pt,
                couleur=couleur,
            )
            self.y_mm += interligne
        self.y_mm += 1.5

    def dessiner_encadre_info(
        self,
        titre: str,
        lignes: list[str],
        couleur_accent: tuple[float, float, float] = COULEUR_SECONDAIRE,
        couleur_fond: tuple[float, float, float] = COULEUR_FOND_ZEBRA,
    ) -> None:
        """Dessine un encadré informatif avec bordure gauche accentuée."""
        if self.page is None:
            self.nouvelle_page()
        lignes_decoupees: list[str] = []
        for lg in lignes:
            lignes_decoupees.extend(
                decouper_texte_lignes(lg, self.largeur_utile - 8.0, police="H", taille_pt=8.0)
            )
        h_tot = 6.5 + len(lignes_decoupees) * 3.8 + 2.5
        self.verifier_espace(h_tot + 2.0)
        assert self.page is not None

        self.page.dessiner_rectangle(
            self.marge_g,
            self.y_mm,
            self.largeur_utile,
            h_tot,
            remplissage=couleur_fond,
            bordure=COULEUR_BORDURE,
            epaisseur_pt=0.4,
        )
        self.page.dessiner_rectangle(
            self.marge_g,
            self.y_mm,
            1.6,
            h_tot,
            remplissage=couleur_accent,
        )
        self.page.dessiner_texte(
            self.marge_g + 4.0,
            self.y_mm + 4.8,
            titre,
            police="HB",
            taille_pt=8.5,
            couleur=couleur_accent,
        )
        y_cur = self.y_mm + 8.8
        for lg in lignes_decoupees:
            self.page.dessiner_texte(
                self.marge_g + 4.0,
                y_cur,
                lg,
                police="H",
                taille_pt=8.0,
                couleur=COULEUR_TEXTE,
            )
            y_cur += 3.8
        self.y_mm += h_tot + 3.0

    def dessiner_grille_kpi(self, cartes: list[dict[str, Any]], par_ligne: int = 4) -> None:
        """Dessine une grille d'encarts KPI (titre, valeur, détail, couleur)."""
        if not cartes:
            return
        if self.page is None:
            self.nouvelle_page()
        ecart = 3.0
        h_carte = 21.0
        for i in range(0, len(cartes), par_ligne):
            lot = cartes[i : i + par_ligne]
            self.verifier_espace(h_carte + 3.0)
            assert self.page is not None
            nb = len(lot)
            w_carte = (self.largeur_utile - ecart * (nb - 1)) / nb
            for idx, carte in enumerate(lot):
                x = self.marge_g + idx * (w_carte + ecart)
                accent = carte.get("couleur", COULEUR_PRIMAIRE)
                self.page.dessiner_rectangle(
                    x,
                    self.y_mm,
                    w_carte,
                    h_carte,
                    remplissage=COULEUR_FOND_ZEBRA,
                    bordure=COULEUR_BORDURE,
                    epaisseur_pt=0.5,
                )
                self.page.dessiner_rectangle(x, self.y_mm, w_carte, 1.8, remplissage=accent)
                self.page.dessiner_texte(
                    x + 2.5,
                    self.y_mm + 6.2,
                    str(carte.get("titre", "")),
                    police="HB",
                    taille_pt=7.5,
                    couleur=COULEUR_TEXTE_DISCRET,
                )
                # Ajustement auto de la taille de valeur si longue
                val_txt = str(carte.get("valeur", ""))
                taille_val = 12.0
                if largeur_texte_mm(val_txt, "HB", taille_val) > (w_carte - 5.0):
                    taille_val = 10.0
                self.page.dessiner_texte(
                    x + 2.5,
                    self.y_mm + 13.0,
                    val_txt,
                    police="HB",
                    taille_pt=taille_val,
                    couleur=accent,
                )
                detail = str(carte.get("detail", ""))
                if detail:
                    lg_det = decouper_texte_lignes(
                        detail, w_carte - 5.0, police="H", taille_pt=7.0, max_lignes=1
                    )[0]
                    self.page.dessiner_texte(
                        x + 2.5,
                        self.y_mm + 18.2,
                        lg_det,
                        police="H",
                        taille_pt=7.0,
                        couleur=COULEUR_TEXTE_DISCRET,
                    )
            self.y_mm += h_carte + 3.5

    def dessiner_tableau(
        self,
        colonnes: list[dict[str, Any]],
        lignes: list[dict[str, Any]],
        taille_pt: float = 8.0,
        hauteur_ligne_base: float = 5.2,
        padding_x: float = 1.6,
        message_vide: str = "Aucune donnée sur la période.",
    ) -> None:
        """Composant TableBuilder multi-pages avec répétition d'en-têtes, wrap, barres et badges.

        Chaque colonne : {"titre": str, "largeur": float (mm), "align": "left"|"right"|"center"}
        Chaque ligne : {
            "valeurs": list[str],
            "style": "normal"|"section"|"sous_total"|"total"|"alerte"|"ok",
            "couleurs_texte": dict[int, tuple[float, float, float]] (optionnel),
            "barre_col": int (index de colonne pour barre progression, optionnel),
            "barre_pct": float (0..150, optionnel),
            "badge_col": int (index de colonne pour badge coloré, optionnel),
            "badge_type": "ok"|"alerte"|"warn"|"info" (optionnel),
        }
        """
        if self.page is None:
            self.nouvelle_page()

        # Normalisation proportionnelle des largeurs pour coller exactement à largeur_utile
        somme_w = sum(float(c["largeur"]) for c in colonnes)
        ratio = self.largeur_utile / somme_w if somme_w > 0 else 1.0
        cols = [
            {
                "titre": c["titre"],
                "largeur": float(c["largeur"]) * ratio,
                "align": c.get("align", "left"),
            }
            for c in colonnes
        ]

        h_entete = 6.2

        def _dessiner_entete_tableau() -> None:
            assert self.page is not None
            self.page.dessiner_rectangle(
                self.marge_g,
                self.y_mm,
                self.largeur_utile,
                h_entete,
                remplissage=COULEUR_FOND_ENTETE,
            )
            x_cur = self.marge_g
            for col in cols:
                self.page.dessiner_texte(
                    x_cur + padding_x,
                    self.y_mm + 4.3,
                    col["titre"],
                    police="HB",
                    taille_pt=max(7.0, taille_pt - 0.3),
                    couleur=COULEUR_BLANC,
                    align=col["align"],
                    largeur_zone_mm=col["largeur"] - 2 * padding_x,
                )
                x_cur += col["largeur"]
            self.y_mm += h_entete

        if not lignes:
            self.verifier_espace(h_entete + 8.0)
            _dessiner_entete_tableau()
            assert self.page is not None
            self.page.dessiner_rectangle(
                self.marge_g,
                self.y_mm,
                self.largeur_utile,
                6.0,
                remplissage=COULEUR_FOND_ZEBRA,
                bordure=COULEUR_BORDURE,
                epaisseur_pt=0.3,
            )
            self.page.dessiner_texte(
                self.marge_g + 3.0,
                self.y_mm + 4.2,
                message_vide,
                police="HI",
                taille_pt=taille_pt,
                couleur=COULEUR_TEXTE_DISCRET,
            )
            self.y_mm += 8.0
            return

        self.verifier_espace(h_entete + hauteur_ligne_base + 2.0)
        _dessiner_entete_tableau()

        interligne = max(3.3, taille_pt * 0.44)
        idx_zebra = 0

        for row in lignes:
            style = row.get("style", "normal")
            valeurs = row.get("valeurs", [])
            couleurs_texte = row.get("couleurs_texte", {})
            barre_col = row.get("barre_col")
            barre_pct = row.get("barre_pct")
            badge_col = row.get("badge_col")
            badge_type = row.get("badge_type", "info")

            if style == "section":
                h_row = 5.6
                if self.verifier_espace(h_row + 6.0):
                    _dessiner_entete_tableau()
                assert self.page is not None
                self.page.dessiner_rectangle(
                    self.marge_g,
                    self.y_mm,
                    self.largeur_utile,
                    h_row,
                    remplissage=COULEUR_FOND_SECTION,
                    bordure=COULEUR_BORDURE,
                    epaisseur_pt=0.3,
                )
                titre_sec = str(valeurs[0]) if valeurs else ""
                self.page.dessiner_texte(
                    self.marge_g + 2.0,
                    self.y_mm + 4.0,
                    titre_sec,
                    police="HB",
                    taille_pt=taille_pt,
                    couleur=COULEUR_PRIMAIRE,
                )
                self.y_mm += h_row
                idx_zebra = 0
                continue

            est_gras = style in ("sous_total", "total")
            police_row = "HB" if est_gras else "H"

            # Découpage multi-lignes par cellule
            cellules_lignes: list[list[str]] = []
            max_nb_lignes = 1
            for ci, col in enumerate(cols):
                txt = str(valeurs[ci]) if ci < len(valeurs) else ""
                if ci == barre_col or ci == badge_col:
                    cellules_lignes.append([txt])
                else:
                    lgs = decouper_texte_lignes(
                        txt,
                        max(4.0, col["largeur"] - 2 * padding_x),
                        police=police_row,
                        taille_pt=taille_pt,
                        max_lignes=3,
                    )
                    cellules_lignes.append(lgs)
                    if len(lgs) > max_nb_lignes:
                        max_nb_lignes = len(lgs)

            h_row = max(hauteur_ligne_base, 1.8 + max_nb_lignes * interligne)
            if self.verifier_espace(h_row + 1.0):
                _dessiner_entete_tableau()

            assert self.page is not None
            fond = None
            if style == "total":
                fond = COULEUR_FOND_TOTAL
            elif style == "sous_total":
                fond = COULEUR_FOND_SOUS_TOTAL
            elif style == "alerte":
                fond = COULEUR_ROUGE_FOND
            elif style == "ok":
                fond = COULEUR_VERT_FOND
            elif idx_zebra % 2 == 1:
                fond = COULEUR_FOND_ZEBRA

            if fond is not None:
                self.page.dessiner_rectangle(
                    self.marge_g,
                    self.y_mm,
                    self.largeur_utile,
                    h_row,
                    remplissage=fond,
                )

            # Ligne de séparation horizontale discrète
            ep_bas = 0.7 if style == "total" else 0.25
            coul_bas = COULEUR_PRIMAIRE if style == "total" else COULEUR_BORDURE
            self.page.dessiner_ligne(
                self.marge_g,
                self.y_mm + h_row,
                self.marge_g + self.largeur_utile,
                self.y_mm + h_row,
                couleur=coul_bas,
                epaisseur_pt=ep_bas,
            )

            x_cur = self.marge_g
            for ci, col in enumerate(cols):
                lgs = cellules_lignes[ci]
                coul_txt = couleurs_texte.get(
                    ci, COULEUR_PRIMAIRE if style == "total" else COULEUR_TEXTE
                )

                if ci == barre_col and barre_pct is not None:
                    # Barre de progression vectorielle + libellé %
                    pct = max(0.0, float(barre_pct))
                    w_zone = col["largeur"] - 2 * padding_x
                    w_barre = max(8.0, w_zone - 12.0)
                    h_barre = 2.6
                    y_barre = self.y_mm + (h_row - h_barre) / 2.0
                    self.page.dessiner_rectangle(
                        x_cur + padding_x,
                        y_barre,
                        w_barre,
                        h_barre,
                        remplissage=(0.88, 0.90, 0.93),
                    )
                    remp = min(100.0, pct) / 100.0
                    coul_barre = COULEUR_ROUGE if pct > 100.0 else (
                        COULEUR_ORANGE if pct >= 85.0 else COULEUR_BLEU_BARRE
                    )
                    if remp > 0.0:
                        self.page.dessiner_rectangle(
                            x_cur + padding_x,
                            y_barre,
                            w_barre * remp,
                            h_barre,
                            remplissage=coul_barre,
                        )
                    self.page.dessiner_texte(
                        x_cur + padding_x,
                        self.y_mm + h_row - 1.5,
                        lgs[0],
                        police="HB" if pct > 100.0 else "H",
                        taille_pt=max(6.8, taille_pt - 0.5),
                        couleur=coul_barre if pct >= 85.0 else COULEUR_TEXTE,
                        align="right",
                        largeur_zone_mm=w_zone,
                    )
                elif ci == badge_col:
                    # Badge statut encadré [VALIDÉ] / [ANOMALIE] / [ALERTE]
                    if badge_type == "ok":
                        b_fond, b_txt = COULEUR_VERT_FOND, COULEUR_VERT
                    elif badge_type == "alerte":
                        b_fond, b_txt = COULEUR_ROUGE_FOND, COULEUR_ROUGE
                    elif badge_type == "warn":
                        b_fond, b_txt = COULEUR_ORANGE_FOND, COULEUR_ORANGE
                    else:
                        b_fond, b_txt = COULEUR_FOND_SECTION, COULEUR_PRIMAIRE
                    bw = col["largeur"] - 2 * padding_x
                    bh = 3.8
                    by = self.y_mm + (h_row - bh) / 2.0
                    self.page.dessiner_rectangle(
                        x_cur + padding_x,
                        by,
                        bw,
                        bh,
                        remplissage=b_fond,
                        bordure=b_txt,
                        epaisseur_pt=0.4,
                    )
                    self.page.dessiner_texte(
                        x_cur + padding_x,
                        by + 2.8,
                        lgs[0],
                        police="HB",
                        taille_pt=max(6.5, taille_pt - 0.8),
                        couleur=b_txt,
                        align="center",
                        largeur_zone_mm=bw,
                    )
                else:
                    y_txt = self.y_mm + 3.6
                    for lg in lgs:
                        self.page.dessiner_texte(
                            x_cur + padding_x,
                            y_txt,
                            lg,
                            police=police_row,
                            taille_pt=taille_pt,
                            couleur=coul_txt,
                            align=col["align"],
                            largeur_zone_mm=col["largeur"] - 2 * padding_x,
                        )
                        y_txt += interligne

                x_cur += col["largeur"]

            self.y_mm += h_row
            if style == "normal":
                idx_zebra += 1

        self.y_mm += 3.0

    def finaliser(self) -> PDFDocument:
        """Inscrit le pied de page avec pagination 'Page X / Y' sur toutes les pages."""
        total = len(self.doc.pages)
        for idx, page in enumerate(self.doc.pages, start=1):
            y_ligne = page.hauteur_mm - 12.0
            y_texte = page.hauteur_mm - 8.2
            page.dessiner_ligne(
                self.marge_g,
                y_ligne,
                page.largeur_mm - self.marge_d,
                y_ligne,
                couleur=COULEUR_BORDURE,
                epaisseur_pt=0.5,
                couche="fg",
            )
            page.dessiner_texte(
                self.marge_g,
                y_texte,
                self.pied_gauche,
                police="H",
                taille_pt=7.2,
                couleur=COULEUR_TEXTE_DISCRET,
                couche="fg",
            )
            page.dessiner_texte(
                page.largeur_mm - self.marge_d,
                y_texte,
                f"Page {idx} / {total}",
                police="HB",
                taille_pt=7.5,
                couleur=COULEUR_PRIMAIRE,
                align="right",
                couche="fg",
            )
        return self.doc
