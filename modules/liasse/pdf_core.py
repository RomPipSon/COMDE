# ==============================================================================
# FICHIER : modules/liasse/pdf_core.py
# RÔLE    : Noyau PDF 1.4 pur (zéro dépendance externe) :
#           - Polices Type1 standard (Helvetica, Helvetica-Bold, Courier, etc.)
#           - Encodage WinAnsiEncoding (cp1252) avec translittération sûre
#           - Largeurs AFM exactes (alignement à droite & retour à la ligne)
#           - Compression zlib (/FlateDecode), signets (/Outlines), xref exact
#           - Orientation A4 Portrait ou Paysage par page
# ==============================================================================
from __future__ import annotations

from datetime import datetime
import math
import os
import struct
import zlib

# Conversion millimètres -> points typographiques PDF (1 pouce = 25.4 mm = 72 pt)
MM_TO_PT = 72.0 / 25.4

# Formats A4 en points
A4_PORTRAIT_PT = (595.2756, 841.8898)
A4_LANDSCAPE_PT = (841.8898, 595.2756)

# Polices PDF standard exposées par le noyau
POLICES_PDF = {
    "H": ("F1", "Helvetica"),
    "HB": ("F2", "Helvetica-Bold"),
    "HI": ("F3", "Helvetica-Oblique"),
    "C": ("F4", "Courier"),
    "CB": ("F5", "Courier-Bold"),
}

# Table de translittération des caractères Unicode hors cp1252 rencontrés dans l'application
_TRANSLITTERATION_UNICODE = {
    "\u202f": " ",   # espace insécable fine
    "\u00a0": " ",   # espace insécable
    "\u2014": "-",   # tiret cadratin (—)
    "\u2013": "-",   # tiret demi-cadratin (–)
    "\u2018": "'",   # guillemet simple gauche
    "\u2019": "'",   # apostrophe typographique
    "\u201c": '"',   # guillemet double gauche
    "\u201d": '"',   # guillemet double droit
    "\u2026": "...", # points de suspension
    "\u2192": "->",  # flèche droite (→)
    "\u2190": "<-",  # flèche gauche (←)
    "\u2194": "<->", # double flèche (↔)
    "\u2264": "<=",  # inférieur ou égal (≤)
    "\u2265": ">=",  # supérieur ou égal (≥)
    "\u2260": "!=",  # différent (≠)
    "\u2605": "*",   # étoile pleine (★)
    "\u2606": "*",   # étoile vide (☆)
    "\u2022": "-",   # puce (•)
    "\u2713": "OK",  # coche (✓)
    "\u2714": "OK",  # coche épaisse (✔)
    "\u2717": "X",   # croix (✗)
    "\u26a0": "!",   # avertissement (⚠)
}

# Largeurs AFM Adobe (en millièmes d'em) pour Helvetica (WinAnsi / cp1252)
_AFM_HELVETICA: dict[int, int] = {
    32: 278, 33: 278, 34: 355, 35: 556, 36: 556, 37: 889, 38: 667, 39: 191,
    40: 333, 41: 333, 42: 389, 43: 584, 44: 278, 45: 333, 46: 278, 47: 278,
    48: 556, 49: 556, 50: 556, 51: 556, 52: 556, 53: 556, 54: 556, 55: 556,
    56: 556, 57: 556, 58: 278, 59: 278, 60: 584, 61: 584, 62: 584, 63: 556,
    64: 1015, 65: 667, 66: 667, 67: 722, 68: 722, 69: 667, 70: 611, 71: 778,
    72: 722, 73: 278, 74: 500, 75: 667, 76: 556, 77: 833, 78: 722, 79: 778,
    80: 667, 81: 778, 82: 722, 83: 667, 84: 611, 85: 722, 86: 667, 87: 944,
    88: 667, 89: 667, 90: 611, 91: 278, 92: 278, 93: 278, 94: 469, 95: 556,
    96: 333, 97: 556, 98: 556, 99: 500, 100: 556, 101: 556, 102: 278, 103: 556,
    104: 556, 105: 222, 106: 222, 107: 500, 108: 222, 109: 833, 110: 556, 111: 556,
    112: 556, 113: 556, 114: 333, 115: 500, 116: 278, 117: 556, 118: 500, 119: 722,
    120: 500, 121: 500, 122: 500, 123: 334, 124: 260, 125: 334, 126: 584,
    # Caractères cp1252 étendus (€ = 0x80, guillemets, accents français)
    128: 556, 130: 222, 131: 556, 132: 333, 133: 1000, 134: 556, 135: 556,
    136: 333, 137: 1000, 138: 667, 139: 333, 140: 1000, 142: 611, 145: 222,
    146: 222, 147: 333, 148: 333, 149: 350, 150: 556, 151: 1000, 152: 333,
    153: 1000, 154: 500, 155: 333, 156: 944, 158: 500, 159: 667,
    160: 278, 161: 333, 162: 556, 163: 556, 164: 556, 165: 556, 166: 260,
    167: 556, 168: 333, 169: 737, 170: 370, 171: 556, 172: 584, 173: 333,
    174: 737, 175: 333, 176: 400, 177: 584, 178: 333, 179: 333, 180: 333,
    181: 556, 182: 537, 183: 278, 184: 333, 185: 333, 186: 365, 187: 556,
    188: 834, 189: 834, 190: 834, 191: 611,
    192: 667, 193: 667, 194: 667, 195: 667, 196: 667, 197: 667, 198: 1000,
    199: 722, 200: 667, 201: 667, 202: 667, 203: 667, 204: 278, 205: 278,
    206: 278, 207: 278, 208: 722, 209: 722, 210: 778, 211: 778, 212: 778,
    213: 778, 214: 778, 215: 584, 216: 778, 217: 722, 218: 722, 219: 722,
    220: 722, 221: 667, 222: 667, 223: 611,
    224: 556, 225: 556, 226: 556, 227: 556, 228: 556, 229: 556, 230: 889,
    231: 500, 232: 556, 233: 556, 234: 556, 235: 556, 236: 278, 237: 278,
    238: 278, 239: 278, 240: 556, 241: 556, 242: 556, 243: 556, 244: 556,
    245: 556, 246: 556, 247: 584, 248: 611, 249: 556, 250: 556, 251: 556,
    252: 556, 253: 500, 254: 556, 255: 500,
}

# Largeurs AFM Adobe (en millièmes d'em) pour Helvetica-Bold (WinAnsi / cp1252)
_AFM_HELVETICA_BOLD: dict[int, int] = {
    32: 278, 33: 333, 34: 474, 35: 556, 36: 556, 37: 889, 38: 722, 39: 238,
    40: 333, 41: 333, 42: 389, 43: 584, 44: 278, 45: 333, 46: 278, 47: 278,
    48: 556, 49: 556, 50: 556, 51: 556, 52: 556, 53: 556, 54: 556, 55: 556,
    56: 556, 57: 556, 58: 333, 59: 333, 60: 584, 61: 584, 62: 584, 63: 611,
    64: 975, 65: 722, 66: 722, 67: 722, 68: 722, 69: 667, 70: 611, 71: 778,
    72: 722, 73: 278, 74: 556, 75: 722, 76: 611, 77: 833, 78: 722, 79: 778,
    80: 667, 81: 778, 82: 722, 83: 667, 84: 611, 85: 722, 86: 667, 87: 944,
    88: 667, 89: 667, 90: 611, 91: 333, 92: 278, 93: 333, 94: 584, 95: 556,
    96: 333, 97: 556, 98: 611, 99: 556, 100: 611, 101: 556, 102: 333, 103: 611,
    104: 611, 105: 278, 106: 278, 107: 556, 108: 278, 109: 889, 110: 611, 111: 611,
    112: 611, 113: 611, 114: 389, 115: 556, 116: 333, 117: 611, 118: 556, 119: 778,
    120: 556, 121: 556, 122: 500, 123: 389, 124: 280, 125: 389, 126: 584,
    128: 556, 130: 278, 131: 556, 132: 500, 133: 1000, 134: 556, 135: 556,
    136: 333, 137: 1000, 138: 667, 139: 333, 140: 1000, 142: 611, 145: 278,
    146: 278, 147: 500, 148: 500, 149: 350, 150: 556, 151: 1000, 152: 333,
    153: 1000, 154: 556, 155: 333, 156: 944, 158: 500, 159: 667,
    160: 278, 161: 333, 162: 556, 163: 556, 164: 556, 165: 556, 166: 280,
    167: 556, 168: 333, 169: 737, 170: 370, 171: 556, 172: 584, 173: 333,
    174: 737, 175: 333, 176: 400, 177: 584, 178: 333, 179: 333, 180: 333,
    181: 611, 182: 556, 183: 278, 184: 333, 185: 333, 186: 365, 187: 556,
    188: 834, 189: 834, 190: 834, 191: 611,
    192: 722, 193: 722, 194: 722, 195: 722, 196: 722, 197: 722, 198: 1000,
    199: 722, 200: 667, 201: 667, 202: 667, 203: 667, 204: 278, 205: 278,
    206: 278, 207: 278, 208: 722, 209: 722, 210: 778, 211: 778, 212: 778,
    213: 778, 214: 778, 215: 584, 216: 778, 217: 722, 218: 722, 219: 722,
    220: 722, 221: 667, 222: 667, 223: 611,
    224: 556, 225: 556, 226: 556, 227: 556, 228: 556, 229: 556, 230: 889,
    231: 556, 232: 556, 233: 556, 234: 556, 235: 556, 236: 278, 237: 278,
    238: 278, 239: 278, 240: 611, 241: 611, 242: 611, 243: 611, 244: 611,
    245: 611, 246: 611, 247: 584, 248: 611, 249: 611, 250: 611, 251: 611,
    252: 611, 253: 556, 254: 611, 255: 556,
}


def normaliser_texte_cp1252(texte: str) -> str:
    """Normalise une chaîne Unicode pour un encodage cp1252 sans erreur."""
    if not texte:
        return ""
    out = str(texte)
    for src, dst in _TRANSLITTERATION_UNICODE.items():
        if src in out:
            out = out.replace(src, dst)
    # Remplacement de secours des caractères encore hors cp1252
    return out.encode("cp1252", errors="replace").decode("cp1252")


def encoder_chaine_pdf(texte: str) -> bytes:
    """Encode une chaîne en littéral PDF cp1252 entre parenthèses avec échappement."""
    propre = normaliser_texte_cp1252(texte)
    brut = propre.encode("cp1252", errors="replace")
    buf = bytearray(b"(")
    for octet in brut:
        if octet in (0x28, 0x29, 0x5C):  # (, ), \
            buf.append(0x5C)
            buf.append(octet)
        elif octet == 0x0A:
            buf.extend(b"\\n")
        elif octet == 0x0D:
            buf.extend(b"\\r")
        elif octet == 0x09:
            buf.append(0x20)
        elif octet < 0x20:
            buf.append(0x20)
        else:
            buf.append(octet)
    buf.append(0x29)
    return bytes(buf)


def largeur_texte_pt(texte: str, police: str = "H", taille_pt: float = 9.0) -> float:
    """Calcule la largeur exacte d'un texte en points PDF selon les métriques AFM."""
    if not texte:
        return 0.0
    propre = normaliser_texte_cp1252(texte)
    octets = propre.encode("cp1252", errors="replace")
    if police in ("C", "CB"):
        # Courier est strictement monospace (600/1000 em par caractère)
        return len(octets) * 0.6 * taille_pt
    table = _AFM_HELVETICA_BOLD if police == "HB" else _AFM_HELVETICA
    total_em = sum(table.get(b, 556) for b in octets)
    return (total_em / 1000.0) * taille_pt


def largeur_texte_mm(texte: str, police: str = "H", taille_pt: float = 9.0) -> float:
    """Calcule la largeur exacte d'un texte en millimètres."""
    return largeur_texte_pt(texte, police=police, taille_pt=taille_pt) / MM_TO_PT


def decouper_texte_lignes(
    texte: str,
    largeur_max_mm: float,
    police: str = "H",
    taille_pt: float = 9.0,
    max_lignes: int | None = None,
) -> list[str]:
    """Découpe un texte en plusieurs lignes tenant dans largeur_max_mm (word-wrap)."""
    propre = normaliser_texte_cp1252(texte).strip()
    if not propre:
        return [""]
    if largeur_max_mm <= 2.0:
        return [propre]

    lignes: list[str] = []
    for paragraphe in propre.splitlines() or [""]:
        mots = paragraphe.split()
        if not mots:
            lignes.append("")
            continue
        courante = ""
        for mot in mots:
            candidat = f"{courante} {mot}".strip() if courante else mot
            if largeur_texte_mm(candidat, police, taille_pt) <= largeur_max_mm:
                courante = candidat
            else:
                if courante:
                    lignes.append(courante)
                    courante = ""
                # Si un mot isolé dépasse la largeur, on le coupe proprement
                if largeur_texte_mm(mot, police, taille_pt) <= largeur_max_mm:
                    courante = mot
                else:
                    morceau = ""
                    for ch in mot:
                        if largeur_texte_mm(morceau + ch, police, taille_pt) <= largeur_max_mm:
                            morceau += ch
                        else:
                            if morceau:
                                lignes.append(morceau)
                            morceau = ch
                    courante = morceau
        if courante:
            lignes.append(courante)

    if max_lignes is not None and len(lignes) > max_lignes:
        lignes = lignes[:max_lignes]
        derniere = lignes[-1]
        while derniere and largeur_texte_mm(derniere + "...", police, taille_pt) > largeur_max_mm:
            derniere = derniere[:-1]
        lignes[-1] = (derniere.rstrip() + "...") if derniere else "..."

    return lignes or [""]


def _paeth_predictor(a: int, b: int, c: int) -> int:
    """Prédicteur de Paeth conforme à la spécification PNG (RFC 2083)."""
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def charger_image_png(chemin_fichier: str) -> dict | None:
    """Décode un fichier PNG 8-bit (RGB, RGBA, Gris, Gris+Alpha ou Palette) en Python pur.

    Retourne un dict {'format': 'png', 'width', 'height', 'rgb_zlib', 'alpha_zlib'} ou None.
    """
    if not chemin_fichier or not os.path.isfile(chemin_fichier):
        return None
    try:
        with open(chemin_fichier, "rb") as f:
            data = f.read()
    except OSError:
        return None

    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None

    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    idat = bytearray()
    plte = b""
    trns = b""
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        pos += 8
        chunk = data[pos : pos + length]
        pos += length + 4  # +4 octets CRC
        if ctype == b"IHDR" and len(chunk) >= 13:
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(
                ">IIBBBBB", chunk[:13]
            )
        elif ctype == b"PLTE":
            plte = chunk
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break

    if bit_depth != 8 or interlace != 0 or color_type not in (0, 2, 3, 4, 6) or width <= 0 or height <= 0:
        return None

    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    bpp = bpp_map[color_type]
    stride = width * bpp
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error:
        return None

    if len(raw) < height * (stride + 1):
        return None

    # Reconstruction des lignes selon les 5 filtres PNG
    lignes_recon = bytearray(height * stride)
    src_off = 0
    for y in range(height):
        filt = raw[src_off]
        src_off += 1
        row_off = y * stride
        prev_off = (y - 1) * stride
        for x in range(stride):
            val = raw[src_off + x]
            a = lignes_recon[row_off + x - bpp] if x >= bpp else 0
            b = lignes_recon[prev_off + x] if y > 0 else 0
            c = lignes_recon[prev_off + x - bpp] if (x >= bpp and y > 0) else 0
            if filt == 0:
                recon = val
            elif filt == 1:
                recon = (val + a) & 0xFF
            elif filt == 2:
                recon = (val + b) & 0xFF
            elif filt == 3:
                recon = (val + ((a + b) >> 1)) & 0xFF
            elif filt == 4:
                recon = (val + _paeth_predictor(a, b, c)) & 0xFF
            else:
                return None
            lignes_recon[row_off + x] = recon
        src_off += stride

    nb_px = width * height
    if color_type == 2:
        return {
            "format": "png",
            "width": width,
            "height": height,
            "color_space": "DeviceRGB",
            "rgb_zlib": zlib.compress(bytes(lignes_recon), level=6),
            "alpha_zlib": None,
        }

    if color_type == 6:
        rgb = bytearray(nb_px * 3)
        alpha = bytearray(nb_px)
        rgb[0::3] = lignes_recon[0::4]
        rgb[1::3] = lignes_recon[1::4]
        rgb[2::3] = lignes_recon[2::4]
        alpha[:] = lignes_recon[3::4]
        return {
            "format": "png",
            "width": width,
            "height": height,
            "color_space": "DeviceRGB",
            "rgb_zlib": zlib.compress(bytes(rgb), level=6),
            "alpha_zlib": zlib.compress(bytes(alpha), level=6),
        }

    if color_type == 0:
        rgb = bytearray(nb_px * 3)
        rgb[0::3] = lignes_recon
        rgb[1::3] = lignes_recon
        rgb[2::3] = lignes_recon
        return {
            "format": "png",
            "width": width,
            "height": height,
            "color_space": "DeviceRGB",
            "rgb_zlib": zlib.compress(bytes(rgb), level=6),
            "alpha_zlib": None,
        }

    if color_type == 4:
        rgb = bytearray(nb_px * 3)
        alpha = bytearray(nb_px)
        gris = lignes_recon[0::2]
        rgb[0::3] = gris
        rgb[1::3] = gris
        rgb[2::3] = gris
        alpha[:] = lignes_recon[1::2]
        return {
            "format": "png",
            "width": width,
            "height": height,
            "color_space": "DeviceRGB",
            "rgb_zlib": zlib.compress(bytes(rgb), level=6),
            "alpha_zlib": zlib.compress(bytes(alpha), level=6),
        }

    # color_type == 3 : Palette indexée (PLTE + tRNS optionnel)
    if not plte:
        return None
    rgb = bytearray(nb_px * 3)
    alpha = bytearray(nb_px) if trns else None
    nb_entrees = len(plte) // 3
    for i, idx in enumerate(lignes_recon):
        p_off = (idx if idx < nb_entrees else 0) * 3
        rgb[i * 3] = plte[p_off]
        rgb[i * 3 + 1] = plte[p_off + 1]
        rgb[i * 3 + 2] = plte[p_off + 2]
        if alpha is not None:
            alpha[i] = trns[idx] if idx < len(trns) else 255
    return {
        "format": "png",
        "width": width,
        "height": height,
        "color_space": "DeviceRGB",
        "rgb_zlib": zlib.compress(bytes(rgb), level=6),
        "alpha_zlib": zlib.compress(bytes(alpha), level=6) if alpha is not None else None,
    }


def charger_image_jpeg(chemin_fichier: str) -> dict | None:
    """Lit un fichier JPEG et ses dimensions SOF pour embarquement natif /DCTDecode."""
    if not chemin_fichier or not os.path.isfile(chemin_fichier):
        return None
    try:
        with open(chemin_fichier, "rb") as f:
            data = f.read()
    except OSError:
        return None

    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None

    pos = 2
    width = height = comps = 0
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF
    }
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if pos + 2 > len(data):
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if marker in sof_markers and pos + 8 <= len(data):
            _, height, width, comps = struct.unpack(">BHHB", data[pos + 2 : pos + 8])
            break
        pos += max(2, seg_len)

    if width <= 0 or height <= 0 or comps not in (1, 3, 4):
        return None

    cs_map = {1: "DeviceGray", 3: "DeviceRGB", 4: "DeviceCMYK"}
    return {
        "format": "jpeg",
        "width": width,
        "height": height,
        "color_space": cs_map[comps],
        "jpeg_bytes": data,
        "alpha_zlib": None,
    }


def charger_image(chemin_fichier: str) -> dict | None:
    """Détecte et charge automatiquement une image PNG ou JPEG en Python pur."""
    if not chemin_fichier or not os.path.isfile(chemin_fichier):
        return None
    try:
        with open(chemin_fichier, "rb") as f:
            entete = f.read(8)
    except OSError:
        return None
    if entete == b"\x89PNG\r\n\x1a\n":
        return charger_image_png(chemin_fichier)
    if entete[:2] == b"\xff\xd8":
        return charger_image_jpeg(chemin_fichier)
    return None


class PDFPage:
    """Représente une page individuelle d'un document PDF 1.4."""

    def __init__(self, paysage: bool = False):
        self.paysage = bool(paysage)
        self.largeur_pt, self.hauteur_pt = (
            A4_LANDSCAPE_PT if self.paysage else A4_PORTRAIT_PT
        )
        self.largeur_mm = self.largeur_pt / MM_TO_PT
        self.hauteur_mm = self.hauteur_pt / MM_TO_PT
        self._bg_cmds: list[bytes] = []
        self._cmds: list[bytes] = []
        self._fg_cmds: list[bytes] = []

    def y_mm_vers_pt(self, y_mm: float) -> float:
        """Convertit une coordonnée Y (origine haut-gauche, mm) en Y PDF (bas-gauche, pt)."""
        return self.hauteur_pt - (y_mm * MM_TO_PT)

    def x_mm_vers_pt(self, x_mm: float) -> float:
        """Convertit une coordonnée X (mm) en points PDF."""
        return x_mm * MM_TO_PT

    def ajouter_cmd(self, cmd: bytes, couche: str = "body") -> None:
        """Ajoute une commande graphique brute dans la couche demandée."""
        if couche == "bg":
            self._bg_cmds.append(cmd)
        elif couche == "fg":
            self._fg_cmds.append(cmd)
        else:
            self._cmds.append(cmd)

    def dessiner_rectangle(
        self,
        x_mm: float,
        y_mm: float,
        w_mm: float,
        h_mm: float,
        remplissage: tuple[float, float, float] | None = None,
        bordure: tuple[float, float, float] | None = None,
        epaisseur_pt: float = 0.5,
        couche: str = "body",
    ) -> None:
        """Dessine un rectangle rempli et/ou encadré (origine haut-gauche en mm)."""
        x_pt = self.x_mm_vers_pt(x_mm)
        y_pt = self.y_mm_vers_pt(y_mm + h_mm)
        w_pt = w_mm * MM_TO_PT
        h_pt = h_mm * MM_TO_PT

        morceaux = [b"q"]
        if remplissage is not None:
            r, g, b = remplissage
            morceaux.append(f"{r:.3f} {g:.3f} {b:.3f} rg".encode("ascii"))
        if bordure is not None:
            r, g, b = bordure
            morceaux.append(f"{r:.3f} {g:.3f} {b:.3f} RG {epaisseur_pt:.2f} w".encode("ascii"))
        op = b"B" if (remplissage and bordure) else (b"f" if remplissage else b"S")
        morceaux.append(
            f"{x_pt:.2f} {y_pt:.2f} {w_pt:.2f} {h_pt:.2f} re ".encode("ascii") + op
        )
        morceaux.append(b"Q")
        self.ajouter_cmd(b"\n".join(morceaux), couche=couche)

    def dessiner_ligne(
        self,
        x1_mm: float,
        y1_mm: float,
        x2_mm: float,
        y2_mm: float,
        couleur: tuple[float, float, float] = (0.75, 0.75, 0.75),
        epaisseur_pt: float = 0.5,
        couche: str = "body",
    ) -> None:
        """Trace un segment droit entre deux points (mm)."""
        x1 = self.x_mm_vers_pt(x1_mm)
        y1 = self.y_mm_vers_pt(y1_mm)
        x2 = self.x_mm_vers_pt(x2_mm)
        y2 = self.y_mm_vers_pt(y2_mm)
        r, g, b = couleur
        cmd = (
            f"q {r:.3f} {g:.3f} {b:.3f} RG {epaisseur_pt:.2f} w "
            f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S Q"
        ).encode("ascii")
        self.ajouter_cmd(cmd, couche=couche)

    def dessiner_texte(
        self,
        x_mm: float,
        y_mm: float,
        texte: str,
        police: str = "H",
        taille_pt: float = 9.0,
        couleur: tuple[float, float, float] = (0.10, 0.10, 0.12),
        align: str = "left",
        largeur_zone_mm: float | None = None,
        couche: str = "body",
    ) -> None:
        """Écrit une ligne de texte à la ligne de base y_mm (left, right ou center)."""
        if texte is None or texte == "":
            return
        code_f = POLICES_PDF.get(police, POLICES_PDF["H"])[0]
        x_pt = self.x_mm_vers_pt(x_mm)
        y_pt = self.y_mm_vers_pt(y_mm)

        if align == "right":
            w_txt = largeur_texte_pt(texte, police=police, taille_pt=taille_pt)
            if largeur_zone_mm is not None:
                x_pt = self.x_mm_vers_pt(x_mm + largeur_zone_mm) - w_txt
            else:
                x_pt = x_pt - w_txt
        elif align == "center":
            w_txt = largeur_texte_pt(texte, police=police, taille_pt=taille_pt)
            if largeur_zone_mm is not None:
                x_pt = self.x_mm_vers_pt(x_mm) + (largeur_zone_mm * MM_TO_PT - w_txt) / 2.0
            else:
                x_pt = x_pt - w_txt / 2.0

        r, g, b = couleur
        lit = encoder_chaine_pdf(texte)
        cmd = (
            f"q {r:.3f} {g:.3f} {b:.3f} rg BT /{code_f} {taille_pt:.2f} Tf "
            f"1 0 0 1 {x_pt:.2f} {y_pt:.2f} Tm "
        ).encode("ascii") + lit + b" Tj ET Q"
        self.ajouter_cmd(cmd, couche=couche)

    def dessiner_filigrane(
        self,
        texte: str,
        taille_pt: float = 28.0,
        couleur: tuple[float, float, float] = (0.89, 0.89, 0.91),
        angle_deg: float = 42.0,
    ) -> None:
        """Dessine un filigrane diagonal centré en arrière-plan de la page."""
        if not texte:
            return
        code_f = POLICES_PDF["HB"][0]
        rad = math.radians(angle_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        w_txt = largeur_texte_pt(texte, police="HB", taille_pt=taille_pt)
        cx = self.largeur_pt / 2.0
        cy = self.hauteur_pt / 2.0
        tx = cx - (w_txt / 2.0) * cos_a
        ty = cy - (w_txt / 2.0) * sin_a
        r, g, b = couleur
        lit = encoder_chaine_pdf(texte)
        cmd = (
            f"q {r:.3f} {g:.3f} {b:.3f} rg BT /{code_f} {taille_pt:.2f} Tf "
            f"{cos_a:.4f} {sin_a:.4f} {-sin_a:.4f} {cos_a:.4f} {tx:.2f} {ty:.2f} Tm "
        ).encode("ascii") + lit + b" Tj ET Q"
        self.ajouter_cmd(cmd, couche="bg")

    def dessiner_image(
        self,
        nom_xobj: str,
        x_mm: float,
        y_mm: float,
        w_mm: float,
        h_mm: float,
        couche: str = "body",
    ) -> None:
        """Affiche un XObject image enregistré aux coordonnées (x_mm, y_mm) haut-gauche."""
        if not nom_xobj:
            return
        x_pt = self.x_mm_vers_pt(x_mm)
        y_pt = self.y_mm_vers_pt(y_mm + h_mm)
        w_pt = w_mm * MM_TO_PT
        h_pt = h_mm * MM_TO_PT
        cmd = (
            f"q {w_pt:.2f} 0 0 {h_pt:.2f} {x_pt:.2f} {y_pt:.2f} cm /{nom_xobj} Do Q"
        ).encode("ascii")
        self.ajouter_cmd(cmd, couche=couche)

    def compiler_flux(self) -> bytes:
        """Assemble le flux graphique complet (arrière-plan -> corps -> premier plan)."""
        toutes = self._bg_cmds + self._cmds + self._fg_cmds
        return b"\n".join(toutes)


class PDFDocument:
    """Constructeur de document PDF 1.4 pur avec zlib, signets /Outlines et xref exact."""

    def __init__(
        self,
        titre: str = "Liasse Comptable",
        auteur: str = "COMDE",
        sujet: str = "Liasse comptable et patrimoniale",
    ):
        self.titre = titre
        self.auteur = auteur
        self.sujet = sujet
        self.pages: list[PDFPage] = []
        self.signets: list[dict] = []
        self.images: dict[str, dict] = {}

    def enregistrer_image(self, chemin_fichier: str) -> tuple[str, int, int] | None:
        """Décode et enregistre une image PNG ou JPEG en ressource XObject (/ImN)."""
        img = charger_image(chemin_fichier)
        if img is None:
            return None
        nom = f"Im{len(self.images) + 1}"
        self.images[nom] = img
        return nom, img["width"], img["height"]

    def enregistrer_image_png(self, chemin_fichier: str) -> tuple[str, int, int] | None:
        """Alias rétrocompatible de enregistrer_image() pour les fichiers PNG."""
        return self.enregistrer_image(chemin_fichier)

    def nouvelle_page(self, paysage: bool = False) -> PDFPage:
        """Ajoute une nouvelle page au document et la retourne."""
        page = PDFPage(paysage=paysage)
        self.pages.append(page)
        return page

    def ajouter_signet(self, titre: str, index_page: int, y_mm: float = 15.0) -> None:
        """Enregistre un signet PDF (/Outlines) pointant vers une page et une hauteur."""
        if not self.pages:
            return
        idx = max(0, min(index_page, len(self.pages) - 1))
        self.signets.append(
            {
                "titre": titre,
                "index_page": idx,
                "y_pt": self.pages[idx].y_mm_vers_pt(y_mm),
            }
        )

    def construire_bytes(self) -> bytes:
        """Sérialise le document complet en octets PDF 1.4 valides."""
        if not self.pages:
            self.nouvelle_page()

        objets: list[bytes] = []

        def allouer_objet(contenu: bytes = b"") -> int:
            objets.append(contenu)
            return len(objets)

        # Objets fixes de structure
        id_catalog = allouer_objet()
        id_pages = allouer_objet()
        id_info = allouer_objet()

        # Objets polices Type1 WinAnsiEncoding
        ids_polices: dict[str, int] = {}
        for _, (code_f, nom_pdf) in POLICES_PDF.items():
            ids_polices[code_f] = allouer_objet(
                (
                    f"<< /Type /Font /Subtype /Type1 /BaseFont /{nom_pdf} "
                    f"/Encoding /WinAnsiEncoding >>"
                ).encode("ascii")
            )

        ressources_polices = " ".join(
            f"/{code_f} {obj_id} 0 R" for code_f, obj_id in ids_polices.items()
        )

        # Objets images XObject (/Image PNG FlateDecode + /SMask, ou JPEG /DCTDecode)
        ids_images: dict[str, int] = {}
        for nom_im, img in self.images.items():
            if img.get("format") == "jpeg":
                j_stream = img["jpeg_bytes"]
                cs = img.get("color_space", "DeviceRGB")
                ids_images[nom_im] = allouer_objet(
                    (
                        f"<< /Type /XObject /Subtype /Image /Width {img['width']} "
                        f"/Height {img['height']} /ColorSpace /{cs} "
                        f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(j_stream)} >>\nstream\n"
                    ).encode("ascii")
                    + j_stream
                    + b"\nendstream"
                )
            else:
                id_smask = None
                if img.get("alpha_zlib") is not None:
                    a_stream = img["alpha_zlib"]
                    id_smask = allouer_objet(
                        (
                            f"<< /Type /XObject /Subtype /Image /Width {img['width']} "
                            f"/Height {img['height']} /ColorSpace /DeviceGray "
                            f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(a_stream)} >>\nstream\n"
                        ).encode("ascii")
                        + a_stream
                        + b"\nendstream"
                    )
                rgb_stream = img["rgb_zlib"]
                smask_str = f" /SMask {id_smask} 0 R" if id_smask is not None else ""
                ids_images[nom_im] = allouer_objet(
                    (
                        f"<< /Type /XObject /Subtype /Image /Width {img['width']} "
                        f"/Height {img['height']} /ColorSpace /DeviceRGB "
                        f"/BitsPerComponent 8{smask_str} /Filter /FlateDecode /Length {len(rgb_stream)} >>\nstream\n"
                    ).encode("ascii")
                    + rgb_stream
                    + b"\nendstream"
                )

        if ids_images:
            ressources_xobj = " ".join(
                f"/{nom_im} {obj_id} 0 R" for nom_im, obj_id in ids_images.items()
            )
            dict_ressources = f"<< /Font << {ressources_polices} >> /XObject << {ressources_xobj} >> >>"
        else:
            dict_ressources = f"<< /Font << {ressources_polices} >> >>"

        # Pages + flux compressés zlib
        ids_pages_list: list[int] = []
        for page in self.pages:
            flux_brut = page.compiler_flux()
            flux_comp = zlib.compress(flux_brut, level=6)
            id_stream = allouer_objet(
                f"<< /Length {len(flux_comp)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
                + flux_comp
                + b"\nendstream"
            )
            id_page = allouer_objet(
                (
                    f"<< /Type /Page /Parent {id_pages} 0 R "
                    f"/MediaBox [0 0 {page.largeur_pt:.2f} {page.hauteur_pt:.2f}] "
                    f"/Resources {dict_ressources} "
                    f"/Contents {id_stream} 0 R >>"
                ).encode("ascii")
            )
            ids_pages_list.append(id_page)

        # Signets (/Outlines) si présents
        id_outlines = None
        if self.signets:
            id_outlines = allouer_objet()
            ids_signets = [allouer_objet() for _ in self.signets]
            for i, sig in enumerate(self.signets):
                id_page_cible = ids_pages_list[sig["index_page"]]
                titre_pdf = encoder_chaine_pdf(sig["titre"])
                liens = [
                    b"<< /Title " + titre_pdf,
                    f"/Parent {id_outlines} 0 R".encode("ascii"),
                    f"/Dest [{id_page_cible} 0 R /XYZ 0 {sig['y_pt']:.2f} null]".encode("ascii"),
                ]
                if i > 0:
                    liens.append(f"/Prev {ids_signets[i - 1]} 0 R".encode("ascii"))
                if i < len(ids_signets) - 1:
                    liens.append(f"/Next {ids_signets[i + 1]} 0 R".encode("ascii"))
                liens.append(b">>")
                objets[ids_signets[i] - 1] = b" ".join(liens)

            objets[id_outlines - 1] = (
                f"<< /Type /Outlines /First {ids_signets[0]} 0 R "
                f"/Last {ids_signets[-1]} 0 R /Count {len(ids_signets)} >>"
            ).encode("ascii")

        # Remplissage /Pages
        kids = " ".join(f"{pid} 0 R" for pid in ids_pages_list)
        objets[id_pages - 1] = (
            f"<< /Type /Pages /Kids [{kids}] /Count {len(ids_pages_list)} >>"
        ).encode("ascii")

        # Remplissage /Catalog
        if id_outlines is not None:
            objets[id_catalog - 1] = (
                f"<< /Type /Catalog /Pages {id_pages} 0 R "
                f"/Outlines {id_outlines} 0 R /PageMode /UseOutlines >>"
            ).encode("ascii")
        else:
            objets[id_catalog - 1] = (
                f"<< /Type /Catalog /Pages {id_pages} 0 R >>"
            ).encode("ascii")

        # Métadonnées /Info
        horodatage_pdf = datetime.now().strftime("D:%Y%m%d%H%M%S")
        objets[id_info - 1] = (
            b"<< /Title "
            + encoder_chaine_pdf(self.titre)
            + b" /Author "
            + encoder_chaine_pdf(self.auteur)
            + b" /Subject "
            + encoder_chaine_pdf(self.sujet)
            + b" /Creator "
            + encoder_chaine_pdf("COMDE - Module Liasse PDF 1.4")
            + b" /CreationDate "
            + encoder_chaine_pdf(horodatage_pdf)
            + b" >>"
        )

        # Sérialisation binaire avec calcul exact des offsets xref
        sortie = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = [0]  # Objet 0 libre

        for idx, contenu in enumerate(objets, start=1):
            offsets.append(len(sortie))
            sortie.extend(f"{idx} 0 obj\n".encode("ascii"))
            sortie.extend(contenu)
            sortie.extend(b"\nendobj\n")

        offset_xref = len(sortie)
        nb_objets = len(objets) + 1
        sortie.extend(f"xref\n0 {nb_objets}\n".encode("ascii"))
        sortie.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            sortie.extend(f"{off:010d} 00000 n \n".encode("ascii"))

        sortie.extend(
            (
                f"trailer\n<< /Size {nb_objets} /Root {id_catalog} 0 R "
                f"/Info {id_info} 0 R >>\nstartxref\n{offset_xref}\n%%EOF\n"
            ).encode("ascii")
        )
        return bytes(sortie)

    def enregistrer(self, chemin_fichier: str) -> str:
        """Écrit le fichier PDF sur disque et retourne son chemin."""
        donnees = self.construire_bytes()
        with open(chemin_fichier, "wb") as f:
            f.write(donnees)
        return chemin_fichier
