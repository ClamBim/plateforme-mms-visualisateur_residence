"""
nav_generator.py — Générateur de navigation spatiale pour la Plateforme MMS
===========================================================================
Autrice : EL FADILI Amal

Module Python pur (sans GUI) qui :
  1. Lit un ou plusieurs CSV de trajectoire (Viametris, MS-50)
  2. Assigne chaque panorama à un étage (seuils d'altitude)
  3. Génère des hotspots de navigation spatialement optimisés
  4. Produit un JSON directement compatible avec la Plateforme MMS

Améliorations majeures vs DVV_multicsv_1_0.py :
  ─ KDTree (scipy) → O(n log n) au lieu de O(n²) pour les voisins
  ─ STRtree (shapely) pour les obstacles DXF → O(log m) par intersection
  ─ Diversité angulaire par secteurs → hotspots répartis sur 360°
  ─ Cohérence bidirectionnelle : si A→B bloqué par mur, B→A aussi bloqué
  ─ Forçage de minimum respecte les obstacles (pas de liens à travers les murs)
  ─ Format de sortie JSON compatible avec app.js (filename, lon, yaw en radians)
  ─ Pas de GUI, importable comme module Flask
"""

import csv
import json
import logging
import math
import os
import tempfile
import shutil
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.spatial import KDTree
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Structure de données
# ─────────────────────────────────────────────────────────────────────────────

class Panorama:
    """Représente un point de vue panoramique avec ses métadonnées."""

    __slots__ = (
        'filename', 'x', 'y', 'z',
        'heading_deg',   # cap caméra en degrés (0=Nord, sens horaire)
        'lat', 'lon',
        'floor',
        'hotspots',      # liste de dicts { target, yaw, pitch }
    )

    def __init__(self, filename: str, x: float, y: float, z: float,
                 heading_deg: float = 0.0,
                 lat: Optional[float] = None,
                 lon: Optional[float] = None):
        self.filename    = filename
        self.x           = float(x)
        self.y           = float(y)
        self.z           = float(z)
        self.heading_deg = float(heading_deg) % 360.0
        self.lat         = lat
        self.lon         = lon
        self.floor       = 0
        self.hotspots: List[dict] = []

    def to_dict(self) -> dict:
        return {
            'filename': self.filename,
            'lat':      self.lat,
            'lon':      self.lon,
            'x':        self.x,
            'y':        self.y,
            'z':        self.z,
            'heading':  self.heading_deg,   # degrés → northOffset Pannellum
            'floor':    self.floor,
            'hotspots': self.hotspots,      # yaw/pitch en radians → app.js * 180/π
        }


# ─────────────────────────────────────────────────────────────────────────────
# Lecture CSV de trajectoire
# ─────────────────────────────────────────────────────────────────────────────

# Noms des colonnes pour chaque format
_VIAMETRIS_COLS = ['ImageName', 'Timestamp', 'X', 'Y', 'Z', 'Roll', 'Pitch', 'Yaw']
_MS50_RENAME    = {
    'file_name':       'ImageName',
    'projectedX[m]':   'X',
    'projectedY[m]':   'Y',
    'projectedZ[m]':   'Z',
    'heading[deg]':    'Yaw',
}


def _clean_filename(name: str) -> str:
    """
    Supprime les extensions dupliquées et garde seulement le basename.
    Ex : 'path/img.jpg.jpg' → 'img.jpg'
    """
    base = os.path.basename(name.strip())
    # Supprimer .jpg.jpg, .jpeg.jpeg, etc.
    lower = base.lower()
    for ext in ('.jpg', '.jpeg', '.png', '.tiff', '.tif'):
        while lower.endswith(ext + ext):
            base  = base[:-(len(ext))]
            lower = base.lower()
    return base


def _parse_row_viametris(row: dict) -> Optional[dict]:
    try:
        return {
            'filename': _clean_filename(row['ImageName']),
            'x':        float(row['X']),
            'y':        float(row['Y']),
            'z':        float(row['Z']),
            'heading':  float(row['Yaw']),
        }
    except (KeyError, ValueError, TypeError):
        return None


def _parse_row_ms50(row: dict) -> Optional[dict]:
    # Renommer les colonnes MS-50 → convention interne
    renamed = {_MS50_RENAME.get(k, k): v for k, v in row.items()}
    return _parse_row_viametris(renamed)


def load_csv(path: str, fmt: str = 'viametris') -> List[Panorama]:
    """
    Charge un CSV de trajectoire et retourne une liste de Panorama.

    Formats supportés :
      'viametris' : ImageName;Timestamp;X;Y;Z;Roll;Pitch;Yaw  (séparateur ;, pas de header)
      'ms50'      : tab-séparé avec header
    """
    fmt       = fmt.lower().strip()
    delimiter = ';' if fmt == 'viametris' else '\t'
    panoramas: List[Panorama] = []
    seen: set = set()

    with open(path, newline='', encoding='utf-8-sig') as f:
        if fmt == 'viametris':
            reader = csv.DictReader(f, fieldnames=_VIAMETRIS_COLS,
                                    delimiter=delimiter)
            parse  = _parse_row_viametris
        else:
            reader = csv.DictReader(f, delimiter=delimiter)
            parse  = _parse_row_ms50

        for row in reader:
            d = parse(row)
            if d is None or not d.get('filename'):
                continue
            fn = d['filename']
            if fn in seen:
                continue
            seen.add(fn)
            panoramas.append(Panorama(
                filename    = fn,
                x           = d['x'],
                y           = d['y'],
                z           = d['z'],
                heading_deg = d['heading'],
            ))

    logger.info(f"CSV '{os.path.basename(path)}' : {len(panoramas)} panoramas chargés")
    return panoramas


# ─────────────────────────────────────────────────────────────────────────────
# Détection d'étage par altitude
# ─────────────────────────────────────────────────────────────────────────────

def assign_floors_by_altitude(panoramas: List[Panorama],
                               floor_altitudes: List[float]) -> None:
    """
    Assigne chaque panorama à un étage selon son altitude Z (coordonnée CSV).

    floor_altitudes : liste des altitudes de référence bas de chaque étage.
    Exemple : [0.0, 3.5, 7.0]
      → étage 0 : Z ∈ [0.0, 3.5)
      → étage 1 : Z ∈ [3.5, 7.0)
      → étage 2 : Z ≥ 7.0
    """
    if not floor_altitudes:
        return

    thresholds = sorted(float(a) for a in floor_altitudes)
    n_floors   = len(thresholds)

    for pano in panoramas:
        z = pano.z
        floor = n_floors - 1  # étage le plus haut par défaut
        for i in range(n_floors - 1):
            if thresholds[i] <= z < thresholds[i + 1]:
                floor = i
                break
        else:
            # z < premier seuil → étage 0 | z ≥ dernier seuil → déjà n_floors-1
            if z < thresholds[0]:
                floor = 0
        pano.floor = floor

    floors_used = sorted({p.floor for p in panoramas})
    counts = {f: sum(1 for p in panoramas if p.floor == f) for f in floors_used}
    logger.info(f"Étages assignés : {counts}")


# ─────────────────────────────────────────────────────────────────────────────
# Chargement DXF et indexation spatiale
# ─────────────────────────────────────────────────────────────────────────────

def load_dxf_obstacles(path: str) -> Tuple[Optional[STRtree], List[LineString]]:
    """
    Charge un fichier DXF et retourne un STRtree pour les requêtes d'intersection.

    Extrait LWPOLYLINE, LINE et POLYLINE → liste de LineString Shapely.
    Le STRtree permet O(log n) par requête vs O(n) en brute-force.
    """
    try:
        import ezdxf
    except ImportError:
        raise ImportError("ezdxf manquant : pip install ezdxf")

    doc   = ezdxf.readfile(path)
    msp   = doc.modelspace()
    geoms: List[LineString] = []

    for entity in msp:
        try:
            etype = entity.dxftype()
            if etype == 'LWPOLYLINE':
                pts = [(p[0], p[1]) for p in entity.get_points()]
                if len(pts) >= 2:
                    if entity.closed and pts[0] != pts[-1]:
                        pts.append(pts[0])
                    geoms.append(LineString(pts))

            elif etype == 'LINE':
                p0 = (entity.dxf.start.x, entity.dxf.start.y)
                p1 = (entity.dxf.end.x,   entity.dxf.end.y)
                geoms.append(LineString([p0, p1]))

            elif etype == 'POLYLINE':
                pts = [(v.dxf.location.x, v.dxf.location.y)
                       for v in entity.vertices]
                if len(pts) >= 2:
                    geoms.append(LineString(pts))
        except Exception:
            continue  # ignorer les entités problématiques

    strtree = STRtree(geoms) if geoms else None
    logger.info(f"DXF '{os.path.basename(path)}' : {len(geoms)} obstacles")
    return strtree, geoms


def _segment_blocked(x1: float, y1: float, x2: float, y2: float,
                     strtree: Optional[STRtree],
                     geoms: List[LineString]) -> bool:
    """
    Retourne True si le segment (x1,y1)→(x2,y2) intersecte un obstacle DXF.
    Utilise STRtree.query() pour filtrer les candidats (O(log n)).
    """
    if strtree is None or not geoms:
        return False
    seg        = LineString([(x1, y1), (x2, y2)])
    candidates = strtree.query(seg)
    for idx in candidates:
        if geoms[idx].intersects(seg):
            return True
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Calculs d'angles
# ─────────────────────────────────────────────────────────────────────────────

def _geographic_azimuth(x1: float, y1: float,
                        x2: float, y2: float) -> float:
    """
    Azimut géographique en radians (0 = Nord, sens horaire).
    Avec X = Est, Y = Nord (coordonnées CC/UTM).
    """
    return math.atan2(x2 - x1, y2 - y1) % (2 * math.pi)


def _relative_yaw_rad(azimuth_rad: float, heading_deg: float) -> float:
    """
    Yaw Pannellum en radians, relatif au cap de la caméra.

    Correspond exactement à computeNavYaw() dans app.js :
        yaw = azimuth_geographic - heading_camera
    normalisé dans [-π, π].
    """
    yaw = azimuth_rad - math.radians(heading_deg)
    # Normaliser dans [-π, π]
    yaw = (yaw + math.pi) % (2 * math.pi) - math.pi
    return yaw


def _pitch_rad(dz: float, horiz_dist: float) -> float:
    """
    Angle de pitch en radians (positif = vers le haut).
    Converti en négatif dans le JSON (convention Pannellum).
    """
    if horiz_dist < 1e-6:
        return math.pi / 2 if dz > 0 else -math.pi / 2
    return math.atan2(dz, horiz_dist)


def _angular_sector(yaw_rad: float, n_sectors: int = 8) -> int:
    """
    Retourne l'index de secteur angulaire (0 .. n_sectors-1).
    Secteur de 45° avec 8 secteurs (par défaut).
    """
    normalized = (yaw_rad + math.pi) % (2 * math.pi)   # [0, 2π]
    return int(normalized / (2 * math.pi) * n_sectors) % n_sectors


# ─────────────────────────────────────────────────────────────────────────────
# Génération des hotspots — algorithme principal optimisé
# ─────────────────────────────────────────────────────────────────────────────

def generate_hotspots(
    panoramas:      List[Panorama],
    max_distance:   float         = 5.0,
    min_hotspots:   int           = 2,
    max_hotspots:   int           = 4,
    floor_dxf:      Dict[int, str] = None,
    use_dxf:        bool          = False,
    same_floor_only: bool         = True,
) -> None:
    """
    Génère et injecte les hotspots de navigation dans chaque Panorama (in-place).

    Algorithme :
      1. KDTree sur (x, y, z) → ne cherche que les voisins dans le rayon
      2. Filtre d'étage (même étage seulement si same_floor_only)
      3. Vérification DXF via STRtree (O(log m) par paire)
      4. Cohérence bidirectionnelle : paires bloquées mémorisées
      5. Sélection par secteurs angulaires (diversité 360°) + complétion par proximité
      6. Garantie de minimum (en respectant les obstacles)
    """
    n = len(panoramas)
    if n == 0:
        return

    # ── 1. KDTree sur les coordonnées 3D ─────────────────────────────────
    coords = np.array([[p.x, p.y, p.z] for p in panoramas], dtype=np.float64)
    kdtree = KDTree(coords)

    # ── 2. Charger les obstacles DXF par étage (cache) ───────────────────
    dxf_cache: Dict[int, Tuple[Optional[STRtree], List]] = {}
    if use_dxf and floor_dxf:
        for floor_idx, dxf_path in (floor_dxf or {}).items():
            if dxf_path and os.path.isfile(dxf_path):
                try:
                    dxf_cache[floor_idx] = load_dxf_obstacles(dxf_path)
                except Exception as e:
                    logger.warning(f"DXF ignoré (étage {floor_idx}) : {e}")

    # ── 3. Ensembles de paires bloquées et liées (pour cohérence bidi) ───
    blocked_pairs: set = set()   # frozenset({i, j})

    # ── 4. Listes de candidats par panorama ──────────────────────────────
    # candidats[i] = list of (dist, yaw_rad, pitch_rad, j)
    candidats: Dict[int, List[Tuple[float, float, float, int]]] = {
        i: [] for i in range(n)
    }

    # Pour chaque panorama, requête dans la sphère de rayon max_distance
    neighbor_lists = kdtree.query_ball_point(coords, r=max_distance)

    for i, neighbors in enumerate(neighbor_lists):
        pi = panoramas[i]
        strtree_i, geoms_i = dxf_cache.get(pi.floor, (None, []))

        for j in neighbors:
            if j <= i:
                continue   # traiter chaque paire une seule fois

            pj  = panoramas[j]
            key = frozenset([i, j])

            # ── Filtre étage ──────────────────────────────────────────
            if same_floor_only and pi.floor != pj.floor:
                continue

            # ── Distance 3D (pour éviter paires < 1 cm) ──────────────
            dist = math.sqrt((pj.x - pi.x)**2 +
                             (pj.y - pi.y)**2 +
                             (pj.z - pi.z)**2)
            if dist < 1e-3:
                continue

            # ── Vérification obstacle DXF (bidirectionnelle) ──────────
            if use_dxf and strtree_i is not None:
                if _segment_blocked(pi.x, pi.y, pj.x, pj.y, strtree_i, geoms_i):
                    blocked_pairs.add(key)
                    continue

            # ── Calcul des angles pour i → j ──────────────────────────
            horiz = math.sqrt((pj.x - pi.x)**2 + (pj.y - pi.y)**2)
            az_ij = _geographic_azimuth(pi.x, pi.y, pj.x, pj.y)
            yaw_i = _relative_yaw_rad(az_ij, pi.heading_deg)
            pit_i = -_pitch_rad(pj.z - pi.z, horiz)   # négatif = Pannellum

            # ── Calcul des angles pour j → i ──────────────────────────
            az_ji = _geographic_azimuth(pj.x, pj.y, pi.x, pi.y)
            yaw_j = _relative_yaw_rad(az_ji, pj.heading_deg)
            pit_j = -_pitch_rad(pi.z - pj.z, horiz)

            candidats[i].append((dist, yaw_i, pit_i, j))
            candidats[j].append((dist, yaw_j, pit_j, i))

    # ── 5. Sélection par diversité angulaire ─────────────────────────────
    N_SECTORS = 8   # 8 secteurs de 45° chacun

    for i in range(n):
        cands = candidats[i]
        if not cands:
            continue

        # Trier par distance croissante
        cands.sort(key=lambda c: c[0])

        selected:      List[Tuple] = []
        sector_used:   Dict[int, bool] = {}

        # Phase A : 1 candidat par secteur angulaire (meilleure diversité)
        for dist, yaw, pitch, j in cands:
            if len(selected) >= max_hotspots:
                break
            sector = _angular_sector(yaw, N_SECTORS)
            if sector not in sector_used:
                sector_used[sector] = True
                selected.append((dist, yaw, pitch, j))

        # Phase B : compléter avec les plus proches (si secteurs épuisés)
        if len(selected) < max_hotspots:
            linked = {s[3] for s in selected}
            for dist, yaw, pitch, j in cands:
                if len(selected) >= max_hotspots:
                    break
                if j not in linked:
                    selected.append((dist, yaw, pitch, j))
                    linked.add(j)

        panoramas[i].hotspots = [
            {
                'target': panoramas[j].filename,
                'yaw':    round(yaw,   5),
                'pitch':  round(pitch, 5),
            }
            for _, yaw, pitch, j in selected
        ]

    # ── 6. Garantie de minimum de hotspots ───────────────────────────────
    # Pour les panoramas sous-connectés, forcer les voisins les plus proches
    # mais SANS traverser les obstacles DXF.
    for i in range(n):
        if len(panoramas[i].hotspots) >= min_hotspots:
            continue

        pi       = panoramas[i]
        linked   = {hs['target'] for hs in panoramas[i].hotspots}
        k_search = min(30, n - 1)

        _, nn_idxs = kdtree.query([pi.x, pi.y, pi.z], k=k_search + 1)

        strtree_i, geoms_i = dxf_cache.get(pi.floor, (None, []))

        for j in nn_idxs[1:]:   # [0] = soi-même
            if len(panoramas[i].hotspots) >= min_hotspots:
                break
            j = int(j)
            pj  = panoramas[j]

            if pj.filename in linked:
                continue
            if same_floor_only and pi.floor != pj.floor:
                continue

            pair = frozenset([i, j])
            if pair in blocked_pairs:
                continue   # respect des obstacles même pour le minimum

            # Vérification DXF si disponible
            if use_dxf and strtree_i is not None:
                if _segment_blocked(pi.x, pi.y, pj.x, pj.y, strtree_i, geoms_i):
                    blocked_pairs.add(pair)
                    continue

            horiz = math.sqrt((pj.x - pi.x)**2 + (pj.y - pi.y)**2)
            az    = _geographic_azimuth(pi.x, pi.y, pj.x, pj.y)
            yaw   = _relative_yaw_rad(az, pi.heading_deg)
            pitch = -_pitch_rad(pj.z - pi.z, horiz)

            panoramas[i].hotspots.append({
                'target': pj.filename,
                'yaw':    round(yaw,   5),
                'pitch':  round(pitch, 5),
            })
            linked.add(pj.filename)


# ─────────────────────────────────────────────────────────────────────────────
# Pipeline principal public
# ─────────────────────────────────────────────────────────────────────────────

def build_navigation_json(
    csv_paths:       List[str],
    csv_format:      str              = 'viametris',
    floor_altitudes: List[float]      = None,
    floor_dxf:       Dict[int, str]   = None,
    max_distance:    float            = 5.0,
    min_hotspots:    int              = 2,
    max_hotspots:    int              = 4,
    building_name:   Optional[str]    = None,
    use_dxf:         bool             = False,
) -> dict:
    """
    Pipeline complet CSV → JSON de navigation.

    Paramètres :
      csv_paths       : liste de chemins vers les CSV de trajectoire
      csv_format      : 'viametris' | 'ms50'
      floor_altitudes : seuils d'altitude par étage (ex: [0, 3.5, 7.0])
      floor_dxf       : { etage: chemin_dxf } pour la détection d'obstacles
      max_distance    : rayon de recherche des voisins (mètres)
      min_hotspots    : minimum de liens par panorama
      max_hotspots    : maximum de liens par panorama
      building_name   : nom du bâtiment (ajouté dans chaque panorama)
      use_dxf         : activer la vérification d'obstacles DXF

    Retourne un dict JSON compatible avec la Plateforme MMS :
      { 'panoramas': [...], 'meta': {...} }
    """
    # ── Chargement et déduplification ─────────────────────────────────────
    all_panoramas: List[Panorama] = []
    seen: set = set()

    for path in csv_paths:
        for pano in load_csv(path, fmt=csv_format):
            if pano.filename not in seen:
                all_panoramas.append(pano)
                seen.add(pano.filename)

    n = len(all_panoramas)
    logger.info(f"Total : {n} panoramas uniques chargés depuis {len(csv_paths)} CSV")

    if n == 0:
        return {'panoramas': [], 'meta': {'total': 0, 'total_links': 0}}

    # ── Détection d'étage ─────────────────────────────────────────────────
    if floor_altitudes:
        assign_floors_by_altitude(all_panoramas, floor_altitudes)
    else:
        logger.info("Pas de seuils d'altitude → tous les panoramas sur l'étage 0")

    # ── Génération des hotspots ────────────────────────────────────────────
    generate_hotspots(
        panoramas      = all_panoramas,
        max_distance   = max_distance,
        min_hotspots   = min_hotspots,
        max_hotspots   = max_hotspots,
        floor_dxf      = floor_dxf or {},
        use_dxf        = use_dxf and bool(floor_dxf),
        same_floor_only= True,
    )

    # ── Statistiques ──────────────────────────────────────────────────────
    total_links  = sum(len(p.hotspots) for p in all_panoramas)
    isolated     = sum(1 for p in all_panoramas if len(p.hotspots) == 0)
    floors_count = len({p.floor for p in all_panoramas})
    logger.info(
        f"Résultat : {total_links} hotspots générés, "
        f"{isolated} panoramas isolés, "
        f"{floors_count} étage(s)"
    )

    # ── Construction du JSON de sortie ────────────────────────────────────
    panoramas_out = []
    for p in all_panoramas:
        d = p.to_dict()
        if building_name:
            d['buildingName'] = building_name
        panoramas_out.append(d)

    return {
        'panoramas': panoramas_out,
        'meta': {
            'total':        n,
            'total_links':  total_links,
            'isolated':     isolated,
            'floors':       floors_count,
            'building':     building_name,
            'max_distance': max_distance,
            'min_hotspots': min_hotspots,
            'max_hotspots': max_hotspots,
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# Entrée directe (usage en ligne de commande)
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    import sys
    import argparse

    logging.basicConfig(level=logging.INFO, format='%(levelname)s  %(message)s')

    parser = argparse.ArgumentParser(
        description='Génère le JSON de navigation MMS depuis un CSV de trajectoire'
    )
    parser.add_argument('csv',            nargs='+',        help='Fichier(s) CSV de trajectoire')
    parser.add_argument('-o', '--output', default='nav_output.json',
                        help='Fichier JSON de sortie (défaut: nav_output.json)')
    parser.add_argument('--format',       default='viametris',
                        choices=['viametris', 'ms50'],
                        help='Format du CSV (défaut: viametris)')
    parser.add_argument('--distance',     type=float, default=5.0,
                        help='Distance max de liaison en mètres (défaut: 5.0)')
    parser.add_argument('--min-hs',       type=int,   default=2,
                        help='Minimum de hotspots par panorama (défaut: 2)')
    parser.add_argument('--max-hs',       type=int,   default=4,
                        help='Maximum de hotspots par panorama (défaut: 4)')
    parser.add_argument('--floors',       type=float, nargs='*',
                        help='Altitudes de référence des étages (ex: 0 3.5 7.0)')
    parser.add_argument('--building',     default=None,
                        help='Nom du bâtiment')

    args = parser.parse_args()

    result = build_navigation_json(
        csv_paths       = args.csv,
        csv_format      = args.format,
        floor_altitudes = args.floors or [],
        max_distance    = args.distance,
        min_hotspots    = args.min_hs,
        max_hotspots    = args.max_hs,
        building_name   = args.building,
    )

    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    meta = result['meta']
    print(f"✅ {meta['total']} panoramas → {args.output}")
    print(f"   Hotspots  : {meta['total_links']} liens")
    print(f"   Isolés    : {meta['isolated']} panoramas sans voisins")
    print(f"   Étages    : {meta['floors']}")
