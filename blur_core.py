"""
blur_core.py
============================================================
Logique de floutage IA extraite de blur_people_bottom_1_0.py
sans interface graphique Tkinter — utilisable comme module Python.

Autrice : EL FADILI Amal
============================================================

Algorithme :
  1. Détection des personnes via YOLOv11 segmentation (classe 0)
  2. Flou gaussien (99×99) appliqué sur chaque masque de segmentation
  3. Flou en bandes verticales sur les 1 000 px inférieurs de l'image
     (cache la monture de la caméra MMS)
  4. Préservation des métadonnées EXIF/ICC (JPEG) et PNG-text (PNG)
"""

import io
import os
import threading

import cv2
import numpy as np
from PIL import Image, PngImagePlugin
from ultralytics import YOLO

# ──────────────────────────────────────────────────────────────
# Singleton du modèle YOLO (chargé une seule fois)
# ──────────────────────────────────────────────────────────────

_model: YOLO | None = None
_model_lock = threading.Lock()   # protège l'inférence (non thread-safe nativement)


def _get_model(model_path: str) -> YOLO:
    """Charge le modèle YOLO une seule fois et le réutilise."""
    global _model
    if _model is None:
        _model = YOLO(model_path)
    return _model


# ──────────────────────────────────────────────────────────────
# Gestion des métadonnées (repris de blur_people_bottom_1_0.py)
# ──────────────────────────────────────────────────────────────

def _read_exif_and_profiles(image_bytes: bytes):
    """
    Lit les métadonnées EXIF, profil ICC et textes PNG depuis des bytes image.
    Retourne (exif_bytes, icc_profile_bytes, png_text_dict).
    """
    exif_bytes = None
    icc_profile = None
    png_text = None
    try:
        with Image.open(io.BytesIO(image_bytes)) as im:
            exif_bytes  = im.info.get("exif", None)
            icc_profile = im.info.get("icc_profile", None)
            if im.format == "PNG":
                png_text = {
                    k: str(v)
                    for k, v in im.info.items()
                    if isinstance(v, (str, int, float))
                }
    except Exception:
        pass
    return exif_bytes, icc_profile, png_text


def _encode_with_metadata(
    np_bgr_img: np.ndarray,
    filename: str,
    src_bytes: bytes,
) -> bytes:
    """
    Encode un tableau NumPy BGR en bytes JPEG/PNG en préservant
    les métadonnées du fichier source.
    """
    pil_img = Image.fromarray(cv2.cvtColor(np_bgr_img, cv2.COLOR_BGR2RGB))
    ext = os.path.splitext(filename)[1].lower()
    exif_bytes, icc_profile, png_text = _read_exif_and_profiles(src_bytes)

    output = io.BytesIO()

    if ext in (".jpg", ".jpeg"):
        save_kwargs: dict = {"format": "JPEG", "quality": 95}
        if exif_bytes:
            save_kwargs["exif"] = exif_bytes
        if icc_profile:
            save_kwargs["icc_profile"] = icc_profile
        pil_img.save(output, **save_kwargs)

    elif ext == ".png":
        pnginfo = PngImagePlugin.PngInfo()
        if png_text:
            for k, v in png_text.items():
                try:
                    pnginfo.add_text(k, v)
                except Exception:
                    pass
        save_kwargs = {"format": "PNG", "pnginfo": pnginfo}
        if icc_profile:
            save_kwargs["icc_profile"] = icc_profile
        pil_img.save(output, **save_kwargs)

    else:
        # Format inconnu : JPEG par défaut
        pil_img.save(output, format="JPEG", quality=95)

    return output.getvalue()


# ──────────────────────────────────────────────────────────────
# Fonction principale publique
# ──────────────────────────────────────────────────────────────

def blur_image_bytes(
    image_bytes: bytes,
    filename: str = "image.jpg",
    model_path: str = "yolo11n-seg.pt",
) -> tuple[bytes, int]:
    """
    Applique le pipeline de floutage vie privée sur une image fournie en bytes.

    Paramètres
    ----------
    image_bytes : bytes
        Contenu brut de l'image (JPEG, PNG…).
    filename : str
        Nom du fichier source (sert à déduire l'extension pour la sauvegarde).
    model_path : str
        Chemin vers le poids YOLO (.pt).

    Retourne
    --------
    (blurred_bytes, people_count)
        blurred_bytes : bytes  — image floutée encodée avec métadonnées
        people_count  : int    — nombre de personnes détectées et floutées
    """
    # --- Décodage ---------------------------------------------------------
    np_arr = np.frombuffer(image_bytes, dtype=np.uint8)
    image  = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Impossible de décoder l'image : {filename}")

    blurred      = image.copy()
    people_count = 0

    # --- Inférence YOLO (protégée par verrou) -----------------------------
    model = _get_model(model_path)
    with _model_lock:
        results = model(image, imgsz=(1024, 2048))[0]

    # --- Floutage des personnes détectées ---------------------------------
    if results.masks is not None:
        for cls, mask in zip(results.boxes.cls, results.masks.xy):
            if int(cls) != 0:          # classe 0 = personne
                continue
            people_count += 1

            binary_mask = np.zeros(image.shape[:2], dtype=np.uint8)
            contour     = mask.astype(np.int32).reshape(-1, 1, 2)
            cv2.drawContours(binary_mask, [contour], -1, 255, thickness=cv2.FILLED)

            temp_blur = cv2.GaussianBlur(blurred, (99, 99), 0)
            blurred[binary_mask == 255] = temp_blur[binary_mask == 255]

    # --- Flou en bandes verticales (1 000 px du bas) ---------------------
    img_h, img_w  = blurred.shape[:2]
    band_height   = 1000
    roi_y_start   = max(0, img_h - band_height)
    bottom_roi    = blurred[roi_y_start:img_h, 0:img_w]

    if bottom_roi.size > 0:
        # Réduire à 1 px de hauteur → bandes verticales nettes
        strip = cv2.resize(
            bottom_roi,
            (bottom_roi.shape[1], 1),
            interpolation=cv2.INTER_AREA,
        )
        vertical_stripes = cv2.resize(
            strip,
            (bottom_roi.shape[1], bottom_roi.shape[0]),
            interpolation=cv2.INTER_NEAREST,
        )
        blurred[roi_y_start:img_h, 0:img_w] = vertical_stripes

    # --- Encodage avec préservation des métadonnées ----------------------
    output_bytes = _encode_with_metadata(blurred, filename, image_bytes)
    return output_bytes, people_count
