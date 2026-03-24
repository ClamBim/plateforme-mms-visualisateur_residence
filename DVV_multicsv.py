#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DVV_multicsv.py  ─  Data Virtual Visit — Multi-CSV / DXF  →  data.json
═══════════════════════════════════════════════════════════════════════════════
Auteure  : IGT AMAL EL FADILI — CLAM BIM
Version  : 2.0  (2026-03)

Ce module génère automatiquement le fichier data.json pour la visite virtuelle
MMS à partir de trajectoires CSV multi-sources et de plans DXF d'étages.

Schéma de sortie (data.json) :
─────────────────────────────────────────────────────────────────────────────
{
  "scenes": [
    {
      "id"           : "img_001.jpg",
      "name"         : "Panorama 001",
      "floor"        : 0,
      "position"     : { "lat": 48.123, "lng": 2.456, "alt": 42.5 },
      "linkHotspots" : [ { "yaw": 1.23, "pitch": -0.05, "target": "img_002.jpg" } ]
    }
  ],
  "floors"  : [ { "id": 0, "name": "RDC", "altitude": 42.0 } ],
  "settings": { "defaultScene": "img_001.jpg", ... }
}
─────────────────────────────────────────────────────────────────────────────

Algorithmes implémentés :
  ① Point-in-Polygon (Shapely)  → attribution étage depuis contours DXF
  ② KD-Tree   (scipy)           → recherche O(n log n) des voisins spatiaux
  ③ Haversine                   → distance géodésique inter-panoramas
  ④ Azimut géographique         → orientation des hotspots (yaw, en radians)
  ⑤ STRtree   (shapely)         → filtrage obstacles DXF en O(log m)
  ⑥ Diversité angulaire          → répartition des hotspots sur 360°

Formats CSV supportés (auto-détection) :
  • Viametris  : filename;timestamp;X;Y;Z;roll;pitch;heading  (sans en-tête)
  • MS-50      : file_name / projectedX[m] / projectedY[m] / heading[deg]  (avec en-tête)
  • Générique  : tout CSV avec colonnes lat/lon ou X/Y reconnaissables

Usage en ligne de commande :
  python DVV_multicsv.py \\
      --csv  traj_rdc.csv traj_n1.csv \\
      --dxf  plans/rdc.dxf plans/n1.dxf \\
      --floor-alts 42.0 46.5 \\
      --out  data.json

Usage comme module Flask :
  from DVV_multicsv import run_dvv_pipeline
  result = run_dvv_pipeline(csv_paths=[...], dxf_plans={0: "rdc.dxf"}, ...)

═══════════════════════════════════════════════════════════════════════════════
"""

import csv
import json
import logging
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

# ── Dépendances optionnelles (graceful degradation) ───────────────────────────
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False
    np = None

try:
    from scipy.spatial import KDTree
    HAS_SCIPY = True
except ImportError:
    HAS_SCIPY = False
    logging.warning("scipy absent → recherche de voisins O(n²) (lent pour > 5 000 panoramas)")

try:
    from shapely.geometry import LineString, Point, Polygon
    from shapely.strtree import STRtree
    HAS_SHAPELY = True
except ImportError:
    HAS_SHAPELY = False
    logging.warning("shapely absent → point-in-polygon désactivé, fallback altitude")

try:
    import ezdxf
    HAS_EZDXF = True
except ImportError:
    HAS_EZDXF = False
    logging.warning("ezdxf absent → parsing DXF désactivé")

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — GÉODÉSIE : Lambert CC  ↔  WGS84
# ══════════════════════════════════════════════════════════════════════════════

# Ellipsoïde GRS80 (adopté par le système RGF93)
_GRS80_A  = 6_378_137.0         # demi grand-axe (m)
_GRS80_E2 = 0.00669437999014    # première excentricité au carré

# Paramètres des projections Lambert Coniques Conformes CC42–CC50
_CC_ZONES: Dict[int, dict] = {
    epsg: dict(
        lon0=math.radians(3.0),
        lat0=math.radians(lat0_deg),
        k0=0.9999,
        x0=1_700_000,
        y0=lat0_deg * 100_000 - 100_000 + 1_000_000 * (lat0_deg - 42) + 1_200_000,
    )
    for epsg, lat0_deg in {
        3942: 42, 3943: 43, 3944: 44, 3945: 45,
        3946: 46, 3947: 47, 3948: 48, 3949: 49, 3950: 50,
    }.items()
}
# Correction manuelle des y0 (valeurs réelles IGN)
_CC_Y0 = {
    3942: 1_200_000, 3943: 2_200_000, 3944: 3_200_000,
    3945: 4_200_000, 3946: 5_200_000, 3947: 6_200_000,
    3948: 7_200_000, 3949: 8_200_000, 3950: 9_200_000,
}
for epsg, y0 in _CC_Y0.items():
    _CC_ZONES[epsg]["y0"] = y0


def infer_cc_zone(x: float, y: float) -> dict:
    """Infère automatiquement la zone CC (EPSG:394x) depuis les valeurs X/Y Lambert."""
    if 1_580_000 <= x <= 1_820_000:
        if   1_075_000 <= y <  1_400_000: return _CC_ZONES[3942]
        elif 2_075_000 <= y <  2_400_000: return _CC_ZONES[3943]
        elif 3_075_000 <= y <  3_400_000: return _CC_ZONES[3944]
        elif 4_075_000 <= y <  4_400_000: return _CC_ZONES[3945]
        elif 5_075_000 <= y <  5_400_000: return _CC_ZONES[3946]
        elif 6_075_000 <= y <  6_400_000: return _CC_ZONES[3947]
        elif 7_075_000 <= y <  7_400_000: return _CC_ZONES[3948]
        elif 8_075_000 <= y <  8_400_000: return _CC_ZONES[3949]
        elif 9_075_000 <= y <  9_400_000: return _CC_ZONES[3950]
    return _CC_ZONES[3944]   # fallback CC44 (France centrale)


def lambert_cc_to_wgs84(x: float, y: float, params: Optional[dict] = None) -> Tuple[float, float]:
    """
    Projection inverse Lambert CC (EPSG:394x) → WGS84 (lat°, lon°).
    Auto-détecte la zone CC si params est None.

    Implémentation conforme à la note technique IGN NT/G 71 (projection LCC à
    1 parallèle standard avec facteur d'échelle k0 ≠ 1).
    """
    if params is None:
        params = infer_cc_zone(x, y)

    a, e2    = _GRS80_A, _GRS80_E2
    e        = math.sqrt(e2)
    lon0     = params["lon0"]
    lat0     = params["lat0"]
    k0       = params["k0"]
    x0, y0   = params["x0"], params["y0"]

    sin_lat0 = math.sin(lat0)
    N0       = a / math.sqrt(1 - e2 * sin_lat0 ** 2)
    t0       = math.tan(math.pi / 4 - lat0 / 2) / \
               ((1 - e * sin_lat0) / (1 + e * sin_lat0)) ** (e / 2)
    n        = sin_lat0                              # exposant de la projection
    F        = (N0 * math.cos(lat0) / n) / t0 ** n
    rho0     = k0 * F * t0 ** n

    dx, dy   = x - x0, y - y0
    rho      = math.copysign(math.sqrt(dx**2 + (rho0 - dy)**2), n)
    theta    = math.atan2(dx, rho0 - dy)

    lon      = theta / n + lon0
    t        = (rho / (k0 * F)) ** (1 / n)

    # Latitude par itération de Newton-Raphson (convergence < 1e-12 rad en ≤ 5 iter)
    lat = math.pi / 2 - 2 * math.atan(t)
    for _ in range(10):
        sin_lat  = math.sin(lat)
        lat_new  = math.pi / 2 - 2 * math.atan(
            t * ((1 - e * sin_lat) / (1 + e * sin_lat)) ** (e / 2)
        )
        if abs(lat_new - lat) < 1e-12:
            lat = lat_new
            break
        lat = lat_new

    return math.degrees(lat), math.degrees(lon)


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — STRUCTURES DE DONNÉES
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class LinkHotspot:
    """Lien de navigation entre deux panoramas dans le viewer."""
    target : str    # id (filename) du panorama cible
    yaw    : float  # azimut horizontal vers la cible (rad, relatif cap caméra)
    pitch  : float  # angle vertical (rad, positif = vers le haut)

    def to_dict(self) -> dict:
        return {
            "target": self.target,
            "yaw"   : round(self.yaw,   6),
            "pitch" : round(self.pitch, 6),
        }


@dataclass
class PanoramaScene:
    """Un panorama 360° avec sa position, son étage et ses liens de navigation."""
    # Identifiant (= nom du fichier image, ex: "img_001.jpg")
    id          : str
    # Coordonnées projetées RGF93/CC (mètres) — calculs de voisinage
    x           : float
    y           : float
    # Altitude altimétrique (mètres NGF-IGN69)
    alt         : float
    # Cap de la caméra (degrés, 0 = Nord, sens horaire)
    heading_deg : float     = 0.0
    # Coordonnées WGS84 (calculées depuis x/y si non fournies dans le CSV)
    lat         : Optional[float] = None
    lon         : Optional[float] = None
    # Numéro d'étage (0 = RDC, 1 = N+1, ...)  — assigné après point-in-polygon
    floor       : int             = 0
    # Liens vers panoramas voisins
    hotspots    : List[LinkHotspot] = field(default_factory=list)
    # Nom affiché dans le viewer
    name        : str             = ""

    def ensure_wgs84(self) -> None:
        """Calcule lat/lon depuis x/y si non disponibles."""
        if self.lat is None or self.lon is None:
            self.lat, self.lon = lambert_cc_to_wgs84(self.x, self.y)

    def to_scene_dict(self) -> dict:
        """Sérialisation au format DVV ─ nœud "scenes[]" du data.json."""
        self.ensure_wgs84()
        return {
            "id"          : self.id,
            "name"        : self.name or self.id,
            "floor"       : self.floor,
            "position"    : {
                "lat": round(self.lat, 8),
                "lng": round(self.lon, 8),
                "alt": round(self.alt, 3),
            },
            "linkHotspots": [hs.to_dict() for hs in self.hotspots],
        }


@dataclass
class DXFFloorPlan:
    """
    Plan d'étage extrait d'un fichier DXF.

    Contient deux types de géométries :
      • boundaries : polygones fermés = contours de la zone navigable de l'étage
      • walls      : segments ouverts = murs/obstacles (pour bloquer les hotspots)
    """
    floor_index : int
    altitude    : float
    boundaries  : List  = field(default_factory=list)   # List[Polygon]  (shapely)
    walls       : List  = field(default_factory=list)   # List[LineString]
    strtree     : Optional[object] = None               # STRtree sur walls
    name        : str  = ""


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 3 — PARSEURS CSV (MULTI-FORMAT, AUTO-DÉTECTION)
# ══════════════════════════════════════════════════════════════════════════════

def _clean_filename(name: str) -> str:
    """Normalise un nom de fichier image (supprime les extensions dupliquées)."""
    base  = os.path.basename(name.strip())
    lower = base.lower()
    for ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
        while lower.endswith(ext + ext):
            base  = base[: -len(ext)]
            lower = base.lower()
    return base


def detect_csv_format(path: str) -> str:
    """
    Détecte automatiquement le format d'un fichier CSV de trajectoire.

    Retourne :
      'viametris'  : CSV sans en-tête, séparateur ';', 1ère valeur = nom image
      'ms50'       : CSV avec en-tête tabulé, colonnes projectedX[m] / heading[deg]
      'generic'    : CSV avec en-tête quelconque (virgule ou ';')
    """
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            first_line = f.readline().strip()
    except UnicodeDecodeError:
        with open(path, newline="", encoding="latin-1") as f:
            first_line = f.readline().strip()

    fields = first_line.split(";")
    first_field = fields[0].strip() if fields else ""

    # Viametris : 1ère valeur = nom de panorama MMS (sans en-tête)
    is_mms_filename = (
        any(first_field.lower().endswith(ext) for ext in (".jpg", ".jpeg", ".png"))
        or "multicams" in first_field.lower()
        or "merged_"   in first_field.lower()
        or "gnss"      in first_field.lower()
        or (len(fields) >= 2 and _looks_like_float(fields[1]))
    )
    if is_mms_filename and len(fields) >= 5:
        return "viametris"

    # MS-50 : en-tête tabulé avec colonnes reconnues
    tab_fields = first_line.split("\t")
    if any("projectedX" in f or "heading[deg]" in f or "file_name" in f for f in tab_fields):
        return "ms50"

    return "generic"


def _looks_like_float(s: str) -> bool:
    try:
        float(s.strip())
        return True
    except ValueError:
        return False


# ── Colonnes reconnues pour le format générique ───────────────────────────────
_COL_FILENAME = ("file_name", "filename", "image", "name", "imagename", "photo",
                 "panorama", "id", "fichier")
_COL_X        = ("projectedx", "x", "easting", "e", "coord_x", "x[m]", "projectedx[m]")
_COL_Y        = ("projectedy", "y", "northing", "n", "coord_y", "y[m]", "projectedy[m]")
_COL_Z        = ("projectedy", "z", "altitude", "alt", "elevation", "z[m]",
                 "projectedz[m]", "altitude_csv", "h", "hauteur")
_COL_LAT      = ("lat", "latitude", "lat_wgs84", "lat_dd")
_COL_LON      = ("lon", "longitude", "lng", "lon_wgs84", "lon_dd", "long")
_COL_HEADING  = ("heading", "yaw", "azimuth", "cap", "orientation",
                 "heading[deg]", "bearing", "course")


def _match_col(headers: List[str], candidates: Tuple[str, ...]) -> Optional[str]:
    """Retourne le premier en-tête correspondant à un candidat (insensible à la casse)."""
    h_lower = {h.lower().strip(): h for h in headers}
    for c in candidates:
        if c.lower() in h_lower:
            return h_lower[c.lower()]
    return None


def load_viametris_csv(path: str) -> List[PanoramaScene]:
    """
    Parser pour le format Viametris (CSV sans en-tête, séparateur ';').

    Colonnes (dans l'ordre) :
      [0] filename  [1] timestamp  [2] X  [3] Y  [4] Z  [5] roll  [6] pitch  [7] heading
    """
    panoramas: List[PanoramaScene] = []
    seen: Set[str] = set()
    skipped = 0

    encoding = "utf-8-sig"
    try:
        with open(path, newline="", encoding=encoding) as _:
            pass
    except UnicodeDecodeError:
        encoding = "latin-1"

    with open(path, newline="", encoding=encoding) as f:
        for line_no, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            fields = [c.strip() for c in line.split(";")]
            if len(fields) < 5:
                skipped += 1
                continue

            filename = _clean_filename(fields[0])
            if not filename or filename in seen:
                continue

            try:
                x       = float(fields[2])
                y       = float(fields[3])
                z       = float(fields[4])
                heading = float(fields[7]) if len(fields) > 7 else 0.0
            except (ValueError, IndexError):
                skipped += 1
                continue

            seen.add(filename)
            panoramas.append(PanoramaScene(
                id          = filename,
                x           = x,
                y           = y,
                alt         = z,
                heading_deg = heading % 360.0,
                name        = filename,
            ))

    if skipped:
        log.warning(f"  Viametris '{Path(path).name}' : {skipped} lignes ignorées")
    log.info(f"  Viametris '{Path(path).name}' : {len(panoramas)} panoramas chargés")
    return panoramas


def load_ms50_csv(path: str) -> List[PanoramaScene]:
    """
    Parser pour le format MS-50 (CSV avec en-tête tabulé).

    Colonnes attendues : file_name, projectedX[m], projectedY[m],
                         projectedZ[m] (ou alt), heading[deg]
    """
    panoramas: List[PanoramaScene] = []
    seen: Set[str] = set()

    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, delimiter="\t")
        headers = reader.fieldnames or []

        col_file = _match_col(headers, _COL_FILENAME) or "file_name"
        col_x    = _match_col(headers, _COL_X)
        col_y    = _match_col(headers, _COL_Y)
        col_z    = _match_col(headers, _COL_Z)
        col_hdg  = _match_col(headers, _COL_HEADING)

        if not col_x or not col_y:
            log.error(f"MS-50 '{path}' : colonnes X/Y introuvables dans {headers}")
            return []

        for row in reader:
            filename = _clean_filename(row.get(col_file, ""))
            if not filename or filename in seen:
                continue
            try:
                x       = float(row[col_x])
                y       = float(row[col_y])
                z       = float(row[col_z]) if col_z and row.get(col_z) else 0.0
                heading = float(row[col_hdg]) if col_hdg and row.get(col_hdg) else 0.0
            except (ValueError, TypeError):
                continue

            seen.add(filename)
            panoramas.append(PanoramaScene(
                id          = filename,
                x           = x,
                y           = y,
                alt         = z,
                heading_deg = heading % 360.0,
                name        = filename,
            ))

    log.info(f"  MS-50 '{Path(path).name}' : {len(panoramas)} panoramas chargés")
    return panoramas


def load_generic_csv(path: str) -> List[PanoramaScene]:
    """
    Parser générique : CSV avec en-tête (virgule ou ';').
    Détecte automatiquement les colonnes disponibles.
    Supporte lat/lon WGS84 directement ou X/Y CC.
    """
    panoramas: List[PanoramaScene] = []
    seen: Set[str] = set()

    with open(path, newline="", encoding="utf-8-sig") as f:
        # Détecter le séparateur depuis la première ligne
        sample = f.read(512)
        f.seek(0)
        sep = ";" if sample.count(";") >= sample.count(",") else ","
        reader = csv.DictReader(f, delimiter=sep)
        headers = reader.fieldnames or []

    col_file = _match_col(headers, _COL_FILENAME)
    col_x    = _match_col(headers, _COL_X)
    col_y    = _match_col(headers, _COL_Y)
    col_z    = _match_col(headers, _COL_Z)
    col_lat  = _match_col(headers, _COL_LAT)
    col_lon  = _match_col(headers, _COL_LON)
    col_hdg  = _match_col(headers, _COL_HEADING)

    if not col_file:
        log.error(f"Générique '{path}' : colonne nom de fichier introuvable")
        return []
    if not col_x and not col_lat:
        log.error(f"Générique '{path}' : aucune colonne de coordonnées trouvée")
        return []

    with open(path, newline="", encoding="utf-8-sig") as f:
        sep = ";" if ";" in f.read(512) else ","
        f.seek(0)
        for row in csv.DictReader(f, delimiter=sep):
            filename = _clean_filename(row.get(col_file, ""))
            if not filename or filename in seen:
                continue

            try:
                heading = float(row[col_hdg]) if col_hdg and row.get(col_hdg) else 0.0
                z       = float(row[col_z])   if col_z  and row.get(col_z)   else 0.0

                if col_x and col_y and row.get(col_x):
                    x = float(row[col_x])
                    y = float(row[col_y])
                    lat = float(row[col_lat]) if col_lat and row.get(col_lat) else None
                    lon = float(row[col_lon]) if col_lon and row.get(col_lon) else None
                elif col_lat and col_lon:
                    lat = float(row[col_lat])
                    lon = float(row[col_lon])
                    # Pas de X/Y projetés → on utilisera lat/lon directement
                    # (pas de calcul KDTree possible en mètres sans projection)
                    x, y = lon * 111_319.5, lat * 110_540.0   # approx. pour KDTree
                else:
                    continue
            except (ValueError, TypeError, KeyError):
                continue

            seen.add(filename)
            panoramas.append(PanoramaScene(
                id          = filename,
                x           = x,
                y           = y,
                alt         = z,
                heading_deg = heading % 360.0,
                lat         = lat,
                lon         = lon,
                name        = filename,
            ))

    log.info(f"  Générique '{Path(path).name}' : {len(panoramas)} panoramas chargés")
    return panoramas


def load_csv(path: str, fmt: Optional[str] = None) -> List[PanoramaScene]:
    """
    Point d'entrée universel pour charger un CSV de trajectoire.
    Auto-détecte le format si fmt est None ou 'auto'.
    """
    fmt = fmt or detect_csv_format(path)
    log.info(f"CSV '{Path(path).name}' → format détecté : {fmt}")

    if fmt == "viametris":
        return load_viametris_csv(path)
    elif fmt == "ms50":
        return load_ms50_csv(path)
    else:
        return load_generic_csv(path)


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 4 — PARSEUR DXF (PLANS D'ÉTAGE)
# ══════════════════════════════════════════════════════════════════════════════

def load_dxf_floor_plan(path: str, floor_index: int, altitude: float) -> DXFFloorPlan:
    """
    Charge un fichier DXF et extrait :
      • Les polygones fermés (LWPOLYLINE closed=True, POLYLINE fermée) → boundaries
        Ces polygones définissent les zones navigables de l'étage.
        Utilisés pour le point-in-polygon.
      • Les segments ouverts (LWPOLYLINE open, LINE) → walls
        Ces segments représentent les murs (obstacles de navigation).
        Indexés dans un STRtree pour O(log m) par test d'intersection.

    Paramètres :
      path        — chemin vers le fichier DXF
      floor_index — numéro d'étage (0 = RDC)
      altitude    — altitude de référence de ce niveau (mètres)

    Nécessite : ezdxf, shapely
    """
    plan = DXFFloorPlan(floor_index=floor_index, altitude=altitude,
                        name=f"Étage {floor_index}")

    if not HAS_EZDXF:
        log.error("ezdxf manquant — pip install ezdxf")
        return plan
    if not HAS_SHAPELY:
        log.error("shapely manquant — pip install shapely")
        return plan

    try:
        doc = ezdxf.readfile(path)
    except Exception as exc:
        log.error(f"Impossible de lire '{path}' : {exc}")
        return plan

    msp        = doc.modelspace()
    all_walls  : List = []
    boundary_count = 0

    for entity in msp:
        try:
            etype = entity.dxftype()

            if etype == "LWPOLYLINE":
                pts = [(p[0], p[1]) for p in entity.get_points()]
                if len(pts) < 2:
                    continue

                is_closed = entity.closed or (pts[0] == pts[-1] and len(pts) > 2)

                if is_closed and len(pts) >= 3:
                    # Contour fermé → boundary de zone navigable
                    # S'assurer que le polygone est valide
                    poly = Polygon(pts)
                    if poly.is_valid and poly.area > 0.1:   # > 0.1 m²
                        plan.boundaries.append(poly)
                        boundary_count += 1
                    else:
                        # Essayer de corriger avec buffer(0)
                        poly = poly.buffer(0)
                        if poly.is_valid and not poly.is_empty:
                            plan.boundaries.append(poly)
                            boundary_count += 1
                else:
                    # Segment ouvert → mur/obstacle
                    all_walls.append(LineString(pts))

            elif etype == "LINE":
                p0 = (entity.dxf.start.x, entity.dxf.start.y)
                p1 = (entity.dxf.end.x,   entity.dxf.end.y)
                all_walls.append(LineString([p0, p1]))

            elif etype == "POLYLINE":
                pts = [(v.dxf.location.x, v.dxf.location.y)
                       for v in entity.vertices]
                if len(pts) < 2:
                    continue
                is_closed = getattr(entity, "is_closed", False) or pts[0] == pts[-1]
                if is_closed and len(pts) >= 3:
                    poly = Polygon(pts)
                    if poly.is_valid and poly.area > 0.1:
                        plan.boundaries.append(poly)
                        boundary_count += 1
                else:
                    all_walls.append(LineString(pts))

            elif etype == "ARC":
                # Arc → approximation par polyline (32 segments)
                cx, cy = entity.dxf.center.x, entity.dxf.center.y
                r      = entity.dxf.radius
                a1     = math.radians(entity.dxf.start_angle)
                a2     = math.radians(entity.dxf.end_angle)
                if a2 < a1:
                    a2 += 2 * math.pi
                pts = [
                    (cx + r * math.cos(a1 + i * (a2 - a1) / 32),
                     cy + r * math.sin(a1 + i * (a2 - a1) / 32))
                    for i in range(33)
                ]
                all_walls.append(LineString(pts))

        except Exception:
            continue   # ignorer les entités malformées

    plan.walls   = all_walls
    plan.strtree = STRtree(all_walls) if all_walls else None

    log.info(
        f"  DXF étage {floor_index} '{Path(path).name}' : "
        f"{boundary_count} zones, {len(all_walls)} murs"
    )
    return plan


def load_all_dxf(
    dxf_paths    : List[str],
    floor_indices: List[int],
    floor_alts   : List[float],
) -> Dict[int, DXFFloorPlan]:
    """
    Charge plusieurs DXF (un par étage) et retourne un dictionnaire
    { floor_index → DXFFloorPlan }.

    dxf_paths, floor_indices et floor_alts doivent avoir la même longueur.
    """
    plans: Dict[int, DXFFloorPlan] = {}
    for path, idx, alt in zip(dxf_paths, floor_indices, floor_alts):
        if path and os.path.isfile(path):
            plans[idx] = load_dxf_floor_plan(path, idx, alt)
        else:
            log.warning(f"DXF introuvable : '{path}' (étage {idx} ignoré)")
    return plans


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 4b — PARSEUR POINTCAB (PNG + FICHIER TEXTE DE COORDONNÉES)
# ══════════════════════════════════════════════════════════════════════════════

def parse_pointcab_txt(path: str) -> dict:
    """
    Lit un fichier texte PointCab et extrait les coordonnées des 4 coins.

    Format attendu :
        Merged file = R1.png
        Left bottom corner xyz [m] = 1806800.000000 3181600.000000 93.161731
        Right upper corner xyz [m] = 1807000.000000 3181900.000000 93.161731
        Left upper corner xyz [m]  = 1806800.000000 3181900.000000 93.161731
        Right bottom corner xyz [m]= 1807000.000000 3181600.000000 93.161731
        Lower/Upper Z [m] = 90.4364 93.3838
        Origin [m] = 1806883.052035 3181745.518705 93.161731
        Resolution [m] = 0.1

    Retourne un dict :
        {
          "image_name"  : "R1.png",
          "lb" : (X, Y, Z),   # Left bottom
          "rt" : (X, Y, Z),   # Right upper (top)
          "lt" : (X, Y, Z),   # Left upper
          "rb" : (X, Y, Z),   # Right bottom
          "z_min"       : float,
          "z_max"       : float,
          "origin"      : (X, Y, Z),
          "resolution"  : float,
        }
    """
    result: dict = {}
    _num = r"[-+]?\d+(?:\.\d+)?"
    _xyz = rf"({_num})\s+({_num})\s+({_num})"

    patterns = {
        "image_name" : re.compile(r"Merged\s+file\s*=\s*(.+)",                             re.IGNORECASE),
        "lb"         : re.compile(rf"Left\s+bottom\s+corner\s+xyz\s*\[m\]\s*=\s*{_xyz}",  re.IGNORECASE),
        "rt"         : re.compile(rf"Right\s+upper\s+corner\s+xyz\s*\[m\]\s*=\s*{_xyz}",  re.IGNORECASE),
        "lt"         : re.compile(rf"Left\s+upper\s+corner\s+xyz\s*\[m\]\s*=\s*{_xyz}",   re.IGNORECASE),
        "rb"         : re.compile(rf"Right\s+bottom\s+corner\s+xyz\s*\[m\]\s*=\s*{_xyz}", re.IGNORECASE),
        "z_range"    : re.compile(rf"Lower/Upper\s+Z\s*\[m\]\s*=\s*({_num})\s+({_num})",  re.IGNORECASE),
        "origin"     : re.compile(rf"Origin\s*\[m\]\s*=\s*{_xyz}",                        re.IGNORECASE),
        "resolution" : re.compile(rf"Resolution\s*\[m\]\s*=\s*({_num})",                  re.IGNORECASE),
    }

    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except Exception as exc:
        log.error(f"Impossible de lire '{path}' : {exc}")
        return result

    for key, pat in patterns.items():
        m = pat.search(text)
        if not m:
            continue
        if key == "image_name":
            result[key] = m.group(1).strip()
        elif key == "z_range":
            result["z_min"] = float(m.group(1))
            result["z_max"] = float(m.group(2))
        elif key == "resolution":
            result[key] = float(m.group(1))
        else:
            result[key] = (float(m.group(1)), float(m.group(2)), float(m.group(3)))

    return result


def load_floor_plan_from_pointcab(
    txt_path   : str,
    floor_index: int,
    floor_name : Optional[str] = None,
) -> "DXFFloorPlan":
    """
    Crée un DXFFloorPlan à partir d'un fichier texte PointCab.

    Le polygone de délimitation est le rectangle défini par les 4 coins du
    plan PNG (coordonnées Lambert CC). Nécessite shapely.

    Paramètres :
      txt_path    — chemin vers le fichier texte PointCab (.txt)
      floor_index — numéro d'étage (0 = RDC)
      floor_name  — nom affiché de l'étage (ex: "RDC", "R+1")

    Retourne un DXFFloorPlan avec :
      boundaries = [Polygon(4 coins)]   → utilisé pour point-in-polygon
      walls      = []                    → pas de données de murs PointCab
      strtree    = None
    """
    info  = parse_pointcab_txt(txt_path)
    z_min = info.get("z_min", 0.0)
    z_max = info.get("z_max", 0.0)
    alt   = (z_min + z_max) / 2.0 if (z_min or z_max) else 0.0
    name  = floor_name or info.get("image_name", f"Étage {floor_index}")

    plan = DXFFloorPlan(floor_index=floor_index, altitude=alt, name=name)

    if not HAS_SHAPELY:
        log.warning("shapely absent → point-in-polygon PointCab désactivé")
        return plan

    # Récupérer les 4 coins (X, Y Lambert CC) — sens trigonométrique
    corners_2d = []
    for key in ("lb", "rb", "rt", "lt"):
        if key in info:
            corners_2d.append((info[key][0], info[key][1]))

    if len(corners_2d) < 3:
        # Fallback : si seuls lb et rt sont connus, reconstruire le rectangle
        if "lb" in info and "rt" in info:
            lb = info["lb"]
            rt = info["rt"]
            corners_2d = [
                (lb[0], lb[1]),
                (rt[0], lb[1]),
                (rt[0], rt[1]),
                (lb[0], rt[1]),
            ]
        else:
            log.warning(
                f"PointCab '{txt_path}' : coins insuffisants pour créer un polygone"
            )
            return plan

    poly = Polygon(corners_2d)
    if not poly.is_valid:
        poly = poly.buffer(0)

    if poly.is_valid and not poly.is_empty:
        plan.boundaries.append(poly)
        log.info(
            f"  PointCab étage {floor_index} '{Path(txt_path).name}' : "
            f"1 zone ({poly.area:.0f} m²), alt={alt:.1f} m"
        )
    else:
        log.warning(f"PointCab '{txt_path}' : polygone invalide — étage ignoré")

    return plan


def load_all_floor_plans_pointcab(
    txt_paths  : Dict[int, str],
    floor_names: Optional[Dict[int, str]] = None,
) -> Dict[int, "DXFFloorPlan"]:
    """
    Charge plusieurs fichiers texte PointCab (un par étage) et retourne
    un dictionnaire { floor_index → DXFFloorPlan }.

    Paramètres :
      txt_paths   — { floor_index: chemin_txt }
      floor_names — { floor_index: nom_étage }  (optionnel)
    """
    plans: Dict[int, DXFFloorPlan] = {}
    names = floor_names or {}

    for idx, path in sorted(txt_paths.items()):
        if path and os.path.isfile(path):
            plans[idx] = load_floor_plan_from_pointcab(path, idx, names.get(idx))
        else:
            log.warning(f"PointCab TXT introuvable : '{path}' (étage {idx} ignoré)")

    return plans


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 5 — ATTRIBUTION DES ÉTAGES
# ══════════════════════════════════════════════════════════════════════════════

def assign_floors_by_polygon(
    panoramas : List[PanoramaScene],
    dxf_plans : Dict[int, DXFFloorPlan],
) -> None:
    """
    ① Point-in-Polygon — Attribution étage via contours DXF.

    Pour chaque panorama, teste si son point (x, y) est contenu dans l'un
    des polygones de chaque plan d'étage. L'étage dont le polygone contient
    le point est assigné.

    En cas de conflit (point dans plusieurs polygones d'étages différents),
    l'étage dont le polygone a la plus petite aire est retenu (zone la plus
    précise).

    Complexité : O(n × m) avec STRtree → pratiquement O(n × log m)
    n = nb panoramas, m = nb polygones total
    """
    if not HAS_SHAPELY:
        log.warning("shapely absent → assign_floors_by_polygon ignoré")
        return
    if not dxf_plans:
        return

    # Pré-construire un STRtree par étage pour les boundaries
    boundary_trees: Dict[int, Tuple[object, List]] = {}
    for floor_idx, plan in dxf_plans.items():
        if plan.boundaries:
            tree = STRtree(plan.boundaries)
            boundary_trees[floor_idx] = (tree, plan.boundaries)

    assigned = 0
    for pano in panoramas:
        pt = Point(pano.x, pano.y)
        best_floor = None
        best_area  = float("inf")

        for floor_idx, (tree, polys) in boundary_trees.items():
            # STRtree.query retourne les candidats dont le bounding box intersecte pt
            candidates = tree.query(pt)
            for idx in candidates:
                poly = polys[idx]
                if poly.contains(pt):
                    if poly.area < best_area:
                        best_floor = floor_idx
                        best_area  = poly.area

        if best_floor is not None:
            pano.floor = best_floor
            assigned  += 1

    log.info(f"Point-in-Polygon : {assigned}/{len(panoramas)} panoramas assignés par DXF")


def assign_floors_by_altitude(
    panoramas     : List[PanoramaScene],
    floor_alts    : List[float],
    only_unassigned: bool = False,
) -> None:
    """
    ② Fallback altitude — Attribution étage par seuil d'altitude Z.

    floor_alts : altitudes de référence de chaque étage (mètres, triées).
    Exemple    : [42.0, 46.5]  →  étage 0: Z<46.5, étage 1: Z≥46.5

    Si only_unassigned=True, ne traite que les panoramas encore sur étage 0
    après point-in-polygon (pour les panoramas hors polygones DXF).
    """
    if not floor_alts:
        return

    thresholds = sorted(float(a) for a in floor_alts)
    count = 0

    for pano in panoramas:
        if only_unassigned and pano.floor != 0:
            continue   # déjà assigné par point-in-polygon

        z = pano.alt
        # Attribution par seuil : étage = index du plus grand seuil ≤ z
        floor = 0
        for i, thr in enumerate(thresholds):
            if z >= thr:
                floor = i

        if pano.floor != floor or not only_unassigned:
            pano.floor = floor
            count += 1

    log.info(f"Altitude fallback : {count} panoramas assignés")


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 6 — GÉOMÉTRIE & CALCULS D'ANGLES
# ══════════════════════════════════════════════════════════════════════════════

def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance géodésique en mètres entre deux points WGS84 (formule haversine)."""
    R    = 6_371_000.0   # rayon moyen de la Terre (mètres)
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi       = math.radians(lat2 - lat1)
    dlambda    = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2)**2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def projected_distance_m(x1: float, y1: float, x2: float, y2: float) -> float:
    """Distance euclidienne en mètres dans le plan projeté (RGF93/CC)."""
    return math.sqrt((x2 - x1)**2 + (y2 - y1)**2)


def geographic_azimuth_rad(x1: float, y1: float, x2: float, y2: float) -> float:
    """
    Azimut géographique (0 = Nord, sens horaire) en radians,
    calculé dans le repère projeté (X = Est, Y = Nord).

    Résultat dans [0, 2π].
    """
    return math.atan2(x2 - x1, y2 - y1) % (2 * math.pi)


def relative_yaw_rad(azimuth_rad: float, heading_deg: float) -> float:
    """
    Yaw relatif Pannellum en radians (azimut - cap caméra), normalisé dans [-π, π].

    Correspond exactement à computeNavYaw() dans app.js.
    Pannellum utilise ce yaw + northOffset(heading) pour placer le hotspot
    visuellement dans la direction correcte.
    """
    yaw = azimuth_rad - math.radians(heading_deg)
    return (yaw + math.pi) % (2 * math.pi) - math.pi   # normalisation [-π, π]


def pitch_rad(dz: float, horiz_dist_m: float) -> float:
    """
    Angle de pitch en radians (positif = vers le haut).
    Retourne un pitch négatif (convention Pannellum : regard légèrement vers le bas).
    """
    if horiz_dist_m < 1e-6:
        return math.copysign(math.pi / 2, dz)
    return -math.atan2(dz, horiz_dist_m)   # négatif car Pannellum lève le pitch


def angular_sector(yaw_rad: float, n_sectors: int = 8) -> int:
    """
    Index de secteur angulaire (0 … n_sectors-1).
    Divise le cercle en n_sectors tranches égales (défaut : 8 × 45°).
    """
    normalized = (yaw_rad + math.pi) % (2 * math.pi)   # [0, 2π]
    return int(normalized / (2 * math.pi) * n_sectors) % n_sectors


def segment_blocked(
    x1: float, y1: float,
    x2: float, y2: float,
    strtree,
    walls: List,
) -> bool:
    """
    Test d'intersection du segment (x1,y1)→(x2,y2) avec les murs DXF.
    Utilise le STRtree pour filtrer les candidats en O(log m).
    """
    if strtree is None or not walls:
        return False
    seg        = LineString([(x1, y1), (x2, y2)])
    candidates = strtree.query(seg)
    for idx in candidates:
        if walls[idx].intersects(seg):
            return True
    return False


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 7 — GRAPHE DE NAVIGATION (HOTSPOTS)
# ══════════════════════════════════════════════════════════════════════════════

def build_navigation_graph(
    panoramas          : List[PanoramaScene],
    dxf_plans          : Dict[int, DXFFloorPlan],
    max_distance_m     : float = 5.0,
    min_hotspots       : int   = 2,
    max_hotspots       : int   = 4,
    cross_floor_dist   : float = 8.0,    # rayon élargi pour liens inter-niveaux (escaliers)
    n_angular_sectors  : int   = 8,      # nombre de secteurs pour la diversité directionnelle
    use_dxf_walls      : bool  = True,   # bloquer les liens qui traversent les murs
) -> None:
    """
    Génère les hotspots de navigation et les injecte dans chaque PanoramaScene.

    Algorithme en 6 étapes :
      ① KD-Tree sur (x, y, z) → requête sphérique en O(n log n)
      ② Filtrage d'étage (même étage prioritaire, inter-niveaux dans cross_floor_dist)
      ③ Test d'obstacle DXF via STRtree (O(log m))
      ④ Calcul azimut → yaw relatif cap caméra → pitch
      ⑤ Sélection par diversité angulaire (1 hotspot par secteur de 45°)
      ⑥ Complétion jusqu'à min_hotspots si nécessaire (en respectant les obstacles)
    """
    n = len(panoramas)
    if n == 0:
        return

    # ── ① KD-Tree ────────────────────────────────────────────────────────────
    if HAS_SCIPY and HAS_NUMPY:
        coords = np.array([[p.x, p.y, p.z] for p in panoramas], dtype=np.float64)
        kdtree = KDTree(coords)
        use_kdtree = True
    else:
        use_kdtree = False
        log.warning("KDTree indisponible → O(n²) utilisé")

    # Chercher avec le rayon max (cross_floor_dist ≥ max_distance_m)
    search_radius = max(max_distance_m, cross_floor_dist)

    # ── Candidats : liste de (dist_3d, yaw_rad, pitch_rad, j) pour chaque i ──
    blocked_pairs: Set[frozenset] = set()
    candidates: Dict[int, List[Tuple[float, float, float, int]]] = {i: [] for i in range(n)}

    if use_kdtree:
        neighbor_lists = kdtree.query_ball_point(coords, r=search_radius)
    else:
        # Fallback O(n²) sans scipy
        neighbor_lists = []
        for i in range(n):
            pi = panoramas[i]
            nbrs = []
            for j in range(n):
                if j == i:
                    continue
                pj = panoramas[j]
                d  = math.sqrt((pj.x-pi.x)**2 + (pj.y-pi.y)**2 + (pj.z-pi.z)**2)
                if d <= search_radius:
                    nbrs.append(j)
            neighbor_lists.append(nbrs)

    # ── ② → ④ Construction des candidats ─────────────────────────────────────
    for i, neighbors in enumerate(neighbor_lists):
        pi = panoramas[i]
        # Récupérer le STRtree des murs pour l'étage de pi
        plan_i  = dxf_plans.get(pi.floor)
        strtree_i = plan_i.strtree if plan_i else None
        walls_i   = plan_i.walls   if plan_i else []

        for j in neighbors:
            if j <= i:
                continue   # traiter chaque paire une seule fois

            pj  = panoramas[j]
            key = frozenset([i, j])

            # ── Filtre étage + rayon spécifique ─────────────────────────────
            same_floor = (pi.floor == pj.floor)
            horiz      = projected_distance_m(pi.x, pi.y, pj.x, pj.y)

            if same_floor and horiz > max_distance_m:
                continue   # trop loin sur même étage
            if not same_floor and horiz > cross_floor_dist:
                continue   # trop loin pour un lien inter-niveaux

            dist_3d = math.sqrt(horiz**2 + (pj.alt - pi.alt)**2)
            if dist_3d < 0.05:
                continue   # panoramas quasi-superposés (même position)

            # ── ③ Test obstacle DXF ─────────────────────────────────────────
            if use_dxf_walls and strtree_i is not None:
                if segment_blocked(pi.x, pi.y, pj.x, pj.y, strtree_i, walls_i):
                    blocked_pairs.add(key)
                    continue

            # ── ④ Angles i → j ──────────────────────────────────────────────
            az_ij   = geographic_azimuth_rad(pi.x, pi.y, pj.x, pj.y)
            yaw_i   = relative_yaw_rad(az_ij, pi.heading_deg)
            pitch_i = pitch_rad(pj.alt - pi.alt, horiz)

            # ── Angles j → i ─────────────────────────────────────────────────
            az_ji   = geographic_azimuth_rad(pj.x, pj.y, pi.x, pi.y)
            yaw_j   = relative_yaw_rad(az_ji, pj.heading_deg)
            pitch_j = pitch_rad(pi.alt - pj.alt, horiz)

            candidates[i].append((dist_3d, yaw_i, pitch_i, j))
            candidates[j].append((dist_3d, yaw_j, pitch_j, i))

    # ── ⑤ Sélection par diversité angulaire ──────────────────────────────────
    for i in range(n):
        cands = sorted(candidates[i], key=lambda c: c[0])   # tri par distance
        pi    = panoramas[i]

        selected     : List[Tuple] = []
        sector_taken : Dict[int, bool] = {}

        # Phase A : 1 candidat par secteur angulaire (meilleure répartition 360°)
        for dist, yaw, pitch, j in cands:
            if len(selected) >= max_hotspots:
                break
            sec = angular_sector(yaw, n_angular_sectors)
            if sec not in sector_taken:
                sector_taken[sec] = True
                selected.append((dist, yaw, pitch, j))

        # Phase B : compléter avec les plus proches (si secteurs saturés)
        if len(selected) < max_hotspots:
            already = {s[3] for s in selected}
            for dist, yaw, pitch, j in cands:
                if len(selected) >= max_hotspots:
                    break
                if j not in already:
                    selected.append((dist, yaw, pitch, j))
                    already.add(j)

        pi.hotspots = [
            LinkHotspot(
                target = panoramas[j].id,
                yaw    = round(yaw,   6),
                pitch  = round(pitch, 6),
            )
            for _, yaw, pitch, j in selected
        ]

    # ── ⑥ Garantie de minimum (respecte les obstacles) ───────────────────────
    for i in range(n):
        if len(panoramas[i].hotspots) >= min_hotspots:
            continue

        pi       = panoramas[i]
        linked   = {hs.target for hs in pi.hotspots}
        plan_i   = dxf_plans.get(pi.floor)
        strtree_i = plan_i.strtree if plan_i else None
        walls_i   = plan_i.walls   if plan_i else []

        # Chercher les k plus proches voisins (K = 30 ou n-1)
        k = min(30, n - 1)
        if use_kdtree:
            _, nn_idxs = kdtree.query([pi.x, pi.y, pi.alt], k=k + 1)
        else:
            dists = sorted(
                [(math.sqrt((panoramas[j].x-pi.x)**2 + (panoramas[j].y-pi.y)**2
                            + (panoramas[j].alt-pi.alt)**2), j)
                 for j in range(n) if j != i],
                key=lambda d: d[0]
            )
            nn_idxs = [d[1] for d in dists[:k]]

        for j in (nn_idxs[1:] if use_kdtree else nn_idxs):
            if len(pi.hotspots) >= min_hotspots:
                break
            j = int(j)
            pj = panoramas[j]

            if pj.id in linked:
                continue
            if frozenset([i, j]) in blocked_pairs:
                continue   # respecter les obstacles même pour le minimum

            if use_dxf_walls and strtree_i is not None:
                if segment_blocked(pi.x, pi.y, pj.x, pj.y, strtree_i, walls_i):
                    blocked_pairs.add(frozenset([i, j]))
                    continue

            horiz = projected_distance_m(pi.x, pi.y, pj.x, pj.y)
            az    = geographic_azimuth_rad(pi.x, pi.y, pj.x, pj.y)
            yaw   = relative_yaw_rad(az, pi.heading_deg)
            p     = pitch_rad(pj.alt - pi.alt, horiz)

            pi.hotspots.append(LinkHotspot(target=pj.id, yaw=round(yaw, 6),
                                           pitch=round(p, 6)))
            linked.add(pj.id)


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 8 — GÉNÉRATION DU data.json (SCHÉMA DVV)
# ══════════════════════════════════════════════════════════════════════════════

def build_dvv_floors(
    panoramas  : List[PanoramaScene],
    dxf_plans  : Dict[int, DXFFloorPlan],
    floor_alts : List[float],
) -> List[dict]:
    """
    Construit le tableau "floors" du data.json.

    Chaque entrée contient :
      id        → numéro d'étage (entier)
      name      → "RDC" | "N+1" | "N+2" | ...
      altitude  → altitude de référence (depuis DXF ou floor_alts ou min(Z) de l'étage)
      count     → nombre de panoramas sur cet étage
    """
    floors_set = sorted({p.floor for p in panoramas})
    floors_out = []

    for idx in floors_set:
        count = sum(1 for p in panoramas if p.floor == idx)

        # Altitude de référence : DXF > floor_alts > min(Z panoramas de l'étage)
        if idx in dxf_plans:
            alt = dxf_plans[idx].altitude
        elif idx < len(floor_alts):
            alt = floor_alts[idx]
        else:
            alts = [p.alt for p in panoramas if p.floor == idx]
            alt  = min(alts) if alts else 0.0

        name = "RDC" if idx == 0 else f"N+{idx}"

        floors_out.append({
            "id"       : idx,
            "name"     : name,
            "altitude" : round(alt, 3),
            "count"    : count,
        })

    return floors_out


def generate_data_json(
    panoramas  : List[PanoramaScene],
    dxf_plans  : Dict[int, DXFFloorPlan],
    floor_alts : List[float],
    building_name: Optional[str] = None,
    version    : str = "DVV_multicsv v2.0",
) -> dict:
    """
    Sérialise les panoramas dans le schéma de sortie DVV complet :

    {
      "scenes"  : [...],   ← un objet par panorama
      "floors"  : [...],   ← un objet par étage détecté
      "settings": { ... }  ← paramètres globaux de la visite
    }

    Les coordonnées WGS84 (lat/lng) sont calculées si non disponibles.
    """
    # S'assurer que toutes les positions WGS84 sont calculées
    for p in panoramas:
        p.ensure_wgs84()

    scenes_list = [p.to_scene_dict() for p in panoramas]
    floors_list = build_dvv_floors(panoramas, dxf_plans, floor_alts)

    # Statistiques pour settings
    total_links = sum(len(p.hotspots) for p in panoramas)
    isolated    = sum(1 for p in panoramas if not p.hotspots)
    default_id  = panoramas[0].id if panoramas else ""

    return {
        "scenes"  : scenes_list,
        "floors"  : floors_list,
        "settings": {
            "defaultScene"       : default_id,
            "sceneFadeDuration"  : 1,
            "autoLoad"           : True,
            "generated_by"       : version,
            "building"           : building_name or "",
            "total_scenes"       : len(panoramas),
            "total_links"        : total_links,
            "isolated_panoramas" : isolated,
            "floor_count"        : len(floors_list),
        },
    }


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 9 — PIPELINE PRINCIPAL (API publique)
# ══════════════════════════════════════════════════════════════════════════════

def run_dvv_pipeline(
    csv_paths           : List[str],
    dxf_floor_paths     : Optional[Dict[int, str]]  = None,   # {floor_idx: dxf_path}
    pointcab_txt_paths  : Optional[Dict[int, str]]  = None,   # {floor_idx: txt_path} PointCab
    floor_alts          : Optional[List[float]]     = None,   # seuils altitude par étage
    csv_format          : str                       = "auto",
    max_distance_m      : float                     = 5.0,
    cross_floor_dist    : float                     = 8.0,
    min_hotspots        : int                       = 2,
    max_hotspots        : int                       = 4,
    building_name       : Optional[str]             = None,
    use_dxf_walls       : bool                      = True,
) -> dict:
    """
    Pipeline complet Multi-CSV + Plans d'étages  →  dict DVV (data.json).

    Paramètres :
      csv_paths           — liste de CSV de trajectoire (multi-sessions, multi-caméras)
      dxf_floor_paths     — { floor_index: chemin_dxf } (optionnel, format DXF)
      pointcab_txt_paths  — { floor_index: chemin_txt } (optionnel, format PointCab)
      floor_alts          — altitudes de référence des étages (ex: [42.0, 46.5])
      csv_format          — 'auto'|'viametris'|'ms50'|'generic'
      max_distance_m      — rayon de liaison (même étage, mètres)
      cross_floor_dist    — rayon de liaison inter-niveaux (escaliers, mètres)
      min_hotspots        — garantie de minimum de liens par panorama
      max_hotspots        — maximum de liens par panorama
      building_name       — nom du bâtiment (intégré dans settings)
      use_dxf_walls       — activer le filtrage d'obstacles via DXF

    Retour :
      dict conforme au schéma DVV { "scenes": [...], "floors": [...], "settings": {...} }
    """
    if not csv_paths:
        raise ValueError("Au moins un fichier CSV doit être fourni")

    floor_alts = floor_alts or []
    dxf_plans: Dict[int, DXFFloorPlan] = {}

    # ── Étape 1 : Chargement et fusion des CSV ────────────────────────────────
    log.info("══ Étape 1 : Chargement des CSV ══")
    all_panoramas: List[PanoramaScene] = []
    seen: Set[str] = set()

    for path in csv_paths:
        if not os.path.isfile(path):
            log.warning(f"CSV introuvable : '{path}' — ignoré")
            continue
        for pano in load_csv(path, fmt=(None if csv_format == "auto" else csv_format)):
            if pano.id not in seen:
                all_panoramas.append(pano)
                seen.add(pano.id)

    n = len(all_panoramas)
    log.info(f"Total : {n} panoramas uniques chargés depuis {len(csv_paths)} CSV")
    if n == 0:
        return generate_data_json([], {}, floor_alts, building_name)

    # ── Étape 2 : Chargement des plans d'étages ──────────────────────────────
    if pointcab_txt_paths and HAS_SHAPELY:
        # Priorité : format PointCab (PNG + fichier texte)
        log.info("══ Étape 2 : Chargement des plans PointCab (PNG+TXT) ══")
        dxf_plans = load_all_floor_plans_pointcab(pointcab_txt_paths)
    elif dxf_floor_paths and HAS_EZDXF and HAS_SHAPELY:
        # Format DXF vectoriel
        log.info("══ Étape 2 : Chargement des plans DXF ══")
        floor_indices  = sorted(dxf_floor_paths.keys())
        dxf_paths_list = [dxf_floor_paths[i] for i in floor_indices]
        alts_list      = [
            floor_alts[i] if i < len(floor_alts) else 0.0
            for i in floor_indices
        ]
        dxf_plans = load_all_dxf(dxf_paths_list, floor_indices, alts_list)
    else:
        log.info("Étape 2 : Aucun plan d'étage fourni (fallback altitude)")

    # ── Étape 3 : Attribution des étages ─────────────────────────────────────
    log.info("══ Étape 3 : Attribution des étages ══")

    # Stratégie 1 : point-in-polygon depuis DXF (si disponible)
    if dxf_plans:
        assign_floors_by_polygon(all_panoramas, dxf_plans)
        # Fallback altitude pour les panoramas hors polygones DXF
        if floor_alts:
            assign_floors_by_altitude(all_panoramas, floor_alts, only_unassigned=True)
    elif floor_alts:
        # Stratégie 2 : altitude uniquement (pas de DXF)
        assign_floors_by_altitude(all_panoramas, floor_alts, only_unassigned=False)
    else:
        log.info("Aucun seuil ni DXF → tous les panoramas sur étage 0")

    # Rapport de distribution par étage
    floor_dist = {}
    for p in all_panoramas:
        floor_dist[p.floor] = floor_dist.get(p.floor, 0) + 1
    log.info("Distribution : " + " | ".join(
        f"étage {f}: {c} panos" for f, c in sorted(floor_dist.items())
    ))

    # ── Étape 4 : Calcul WGS84 (conversion Lambert CC → lat/lon) ─────────────
    log.info("══ Étape 4 : Conversion Lambert CC → WGS84 ══")
    for p in all_panoramas:
        p.ensure_wgs84()
    log.info(f"  Exemple — '{all_panoramas[0].id}' : "
             f"lat={all_panoramas[0].lat:.6f}, lon={all_panoramas[0].lon:.6f}")

    # ── Étape 5 : Génération du graphe de navigation ──────────────────────────
    log.info("══ Étape 5 : Construction du graphe de navigation ══")
    build_navigation_graph(
        panoramas         = all_panoramas,
        dxf_plans         = dxf_plans,
        max_distance_m    = max_distance_m,
        min_hotspots      = min_hotspots,
        max_hotspots      = max_hotspots,
        cross_floor_dist  = cross_floor_dist,
        use_dxf_walls     = use_dxf_walls and bool(dxf_plans),
    )

    total_links = sum(len(p.hotspots) for p in all_panoramas)
    isolated    = sum(1 for p in all_panoramas if not p.hotspots)
    log.info(f"  {total_links} liens générés | {isolated} panoramas isolés")

    # ── Étape 6 : Sérialisation data.json ────────────────────────────────────
    log.info("══ Étape 6 : Génération du data.json ══")
    result = generate_data_json(all_panoramas, dxf_plans, floor_alts, building_name)
    log.info(
        f"  data.json : {len(result['scenes'])} scènes, "
        f"{len(result['floors'])} étages, "
        f"{result['settings']['total_links']} liens"
    )
    return result


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 10 — INTERFACE LIGNE DE COMMANDE
# ══════════════════════════════════════════════════════════════════════════════

def main() -> None:
    """
    Entrée principale DVV_multicsv.py en ligne de commande.

    Exemples :
      # Scan mono-niveau (intérieur sans DXF)
      python DVV_multicsv.py --csv traj.csv --out data.json

      # Bâtiment multi-niveaux avec DXF et seuils d'altitude
      python DVV_multicsv.py \\
        --csv traj_rdc.csv traj_n1.csv \\
        --dxf rdc.dxf n1.dxf \\
        --floor-alts 42.0 46.5 \\
        --building "Bâtiment A" \\
        --out data.json

      # Scan extérieur — seuils d'altitude auto-détectés
      python DVV_multicsv.py --csv traj.csv --distance 8 --out data.json
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="DVV_multicsv",
        description=(
            "DVV_multicsv.py — Génération automatique data.json pour visite virtuelle MMS\n"
            "Auteure : IGT AMAL EL FADILI — CLAM BIM\n\n"
            "Algorithmes : Point-in-Polygon (DXF) · KD-Tree · Haversine · Azimut · STRtree"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # ── Arguments principaux ────────────────────────────────────────────────
    parser.add_argument(
        "--csv", nargs="+", required=True, metavar="FILE.csv",
        help="Un ou plusieurs fichiers CSV de trajectoire (multi-sessions supporté)",
    )
    parser.add_argument(
        "-o", "--out", default="data.json", metavar="data.json",
        help="Fichier de sortie JSON (défaut : data.json)",
    )

    # ── Plans DXF ───────────────────────────────────────────────────────────
    parser.add_argument(
        "--dxf", nargs="*", default=[], metavar="FILE.dxf",
        help=(
            "Plans DXF par étage (dans l'ordre croissant : rdc.dxf n1.dxf ...).\n"
            "Doit correspondre au nombre d'étages détectés via --floor-alts."
        ),
    )
    parser.add_argument(
        "--floor-alts", nargs="*", type=float, default=[], metavar="ALT_M",
        help=(
            "Altitudes de référence (mètres) du bas de chaque étage.\n"
            "Exemple : 42.0 46.5  → étage 0 < 46.5m, étage 1 ≥ 46.5m"
        ),
    )

    # ── Paramètres de navigation ─────────────────────────────────────────────
    parser.add_argument("--distance",    type=float, default=5.0,
                        help="Rayon de liaison même étage en mètres (défaut : 5.0)")
    parser.add_argument("--cross-floor", type=float, default=8.0,
                        help="Rayon de liaison inter-niveaux en mètres (défaut : 8.0)")
    parser.add_argument("--min-hs",      type=int,   default=2,
                        help="Minimum de hotspots par panorama (défaut : 2)")
    parser.add_argument("--max-hs",      type=int,   default=4,
                        help="Maximum de hotspots par panorama (défaut : 4)")

    # ── Options diverses ─────────────────────────────────────────────────────
    parser.add_argument("--format",   default="auto",
                        choices=["auto", "viametris", "ms50", "generic"],
                        help="Format CSV (défaut : auto-détection)")
    parser.add_argument("--building", default=None,
                        help="Nom du bâtiment (intégré dans settings)")
    parser.add_argument("--no-dxf-walls", action="store_true",
                        help="Désactiver le filtrage d'obstacles par murs DXF")
    parser.add_argument("--indent", type=int, default=2,
                        help="Indentation JSON de sortie (défaut : 2)")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Mode verbeux (DEBUG)")

    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    # ── Préparation des DXF par étage ────────────────────────────────────────
    dxf_floor_paths: Dict[int, str] = {}
    if args.dxf:
        for i, dxf_path in enumerate(args.dxf):
            dxf_floor_paths[i] = dxf_path
        if args.floor_alts and len(args.floor_alts) < len(args.dxf):
            parser.error(
                f"--floor-alts doit avoir au moins autant de valeurs que --dxf "
                f"({len(args.dxf)} DXF fournis, {len(args.floor_alts)} altitudes)"
            )

    # ── Exécution du pipeline ────────────────────────────────────────────────
    log.info("══════════════════════════════════════════════════════")
    log.info("  DVV_multicsv.py v2.0 — CLAM BIM — IGT AMAL EL FADILI")
    log.info("══════════════════════════════════════════════════════")

    try:
        result = run_dvv_pipeline(
            csv_paths        = args.csv,
            dxf_floor_paths  = dxf_floor_paths or None,
            floor_alts       = args.floor_alts or [],
            csv_format       = args.format,
            max_distance_m   = args.distance,
            cross_floor_dist = args.cross_floor,
            min_hotspots     = args.min_hs,
            max_hotspots     = args.max_hs,
            building_name    = args.building,
            use_dxf_walls    = not args.no_dxf_walls,
        )
    except Exception as exc:
        log.error(f"Erreur pipeline : {exc}")
        sys.exit(1)

    # ── Écriture du fichier de sortie ────────────────────────────────────────
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=args.indent)

    s = result["settings"]
    log.info("══════════════════════════════════════════════════════")
    log.info(f"  ✅ data.json généré : {out_path.resolve()}")
    log.info(f"     Scènes   : {s['total_scenes']}")
    floor_names = ', '.join(fl['name'] for fl in result['floors'])
    log.info(f"     Étages   : {s['floor_count']} ({floor_names})")
    log.info(f"     Liens    : {s['total_links']} hotspots")
    log.info(f"     Isolés   : {s['isolated_panoramas']} panoramas sans voisins")
    log.info("══════════════════════════════════════════════════════")


if __name__ == "__main__":
    main()
