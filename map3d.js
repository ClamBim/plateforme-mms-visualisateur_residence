// ============================================================
// map3d.js - Visualisation 3D GRATUITE sans clé API
// Utilise MapLibre GL JS (open source) + tuiles gratuites
// ============================================================

// Variables globales
let map3D = null;
let map3DMarkers = [];
let map3DViewMode = '2d';
let map3DBuildingsVisible = true;
let map3DTerrainEnabled = false;
let map3DViewCone = null;
let map3DCurrentMarker = null;

// Styles de carte gratuits (sans clé API)
const FREE_MAP_STYLES = {
    // OpenStreetMap standard
    'osm': {
        name: 'OpenStreetMap',
        url: 'https://tiles.openstreetmap.org/{z}/{x}/{y}.png',
        style: createRasterStyle('https://tile.openstreetmap.org/{z}/{x}/{y}.png', '© OpenStreetMap')
    },
    // Satellite Esri (gratuit)
    'satellite': {
        name: 'Satellite',
        url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        style: createRasterStyle('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', '© Esri')
    },
    // CartoDB Positron (clair)
    'light': {
        name: 'Clair',
        url: 'https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png',
        style: createRasterStyle('https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png', '© CartoDB')
    },
    // CartoDB Dark Matter (sombre)
    'dark': {
        name: 'Sombre',
        url: 'https://basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png',
        style: createRasterStyle('https://basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', '© CartoDB')
    },
    // OpenTopoMap (topographique)
    'terrain': {
        name: 'Terrain',
        url: 'https://tile.opentopomap.org/{z}/{x}/{y}.png',
        style: createRasterStyle('https://tile.opentopomap.org/{z}/{x}/{y}.png', '© OpenTopoMap')
    },
    // Stamen Terrain
    'stamen-terrain': {
        name: 'Stamen Terrain',
        style: createRasterStyle('https://tiles.stadiamaps.com/tiles/stamen_terrain/{z}/{x}/{y}.png', '© Stadia Maps')
    },
    // Google Satellite (hybride)
    'google-hybrid': {
        name: 'Google Hybrid',
        style: createRasterStyle('https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}', '© Google')
    },
    // IGN France Ortho
    'ign-ortho': {
        name: '🇫🇷 IGN Ortho',
        style: createRasterStyle(
            'https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=ORTHOIMAGERY.ORTHOPHOTOS&STYLE=normal&FORMAT=image/jpeg&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}',
            '© IGN Géoportail'
        )
    },
    // IGN France Plan
    'ign-plan': {
        name: '🇫🇷 IGN Plan',
        style: createRasterStyle(
            'https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&STYLE=normal&FORMAT=image/png&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}',
            '© IGN Géoportail'
        )
    }
};

// Créer un style raster pour MapLibre
function createRasterStyle(tileUrl, attribution) {
    return {
        version: 8,
        sources: {
            'raster-tiles': {
                type: 'raster',
                tiles: [tileUrl],
                tileSize: 256,
                attribution: attribution
            }
        },
        layers: [{
            id: 'raster-layer',
            type: 'raster',
            source: 'raster-tiles',
            minzoom: 0,
            maxzoom: 22
        }]
    };
}

// ============================================================
// INITIALISATION DE LA CARTE 3D
// ============================================================

function initMap3D(containerId = 'map3d-container') {
    console.log('🗺️ Initialisation de la carte 3D (MapLibre GL - Gratuit)');
    
    // Calculer le centre
    const center = calculateMap3DCenter();
    
    // Créer la carte avec MapLibre GL
    map3D = new maplibregl.Map({
        container: containerId,
        style: FREE_MAP_STYLES['satellite'].style,
        center: [center.lon, center.lat],
        zoom: 17,
        pitch: 45,
        bearing: 0,
        antialias: true,
        maxZoom: 22,
        minZoom: 2
    });
    
    // Ajouter les contrôles de navigation
    map3D.addControl(new maplibregl.NavigationControl({
        visualizePitch: true,
        showCompass: true,
        showZoom: true
    }), 'top-right');
    
    // Ajouter l'échelle
    map3D.addControl(new maplibregl.ScaleControl({
        maxWidth: 200,
        unit: 'metric'
    }), 'bottom-left');
    
    // Ajouter le contrôle plein écran
    map3D.addControl(new maplibregl.FullscreenControl(), 'top-right');
    
    // Ajouter la géolocalisation
    map3D.addControl(new maplibregl.GeolocateControl({
        positionOptions: { enableHighAccuracy: true },
        trackUserLocation: true,
        showUserHeading: true
    }), 'top-right');
    
    // Événement de chargement
    map3D.on('load', () => {
        console.log('✅ Carte 3D chargée avec succès');
        
        // Ajouter les couches de données
        addPanoramaMarkersToMap3D();
        addTrajectoryToMap3D();
        addViewConeToMap3D();
        
        // Ajouter le nuage de points si disponible
        if (window.appPointcloudData && window.appPointcloudData.length > 0) {
            addPointCloudHeatmap();
        }
        
        // Ajuster la vue sur les données
        fitMap3DToBounds();
    });
    
    // Gestion des erreurs
    map3D.on('error', (e) => {
        console.warn('Erreur carte 3D:', e);
    });
    
    return map3D;
}

// ============================================================
// CALCUL DU CENTRE
// ============================================================

function calculateMap3DCenter() {
    if (!stationsData || stationsData.length === 0) {
        return { lat: 43.6, lon: 1.44 }; // Toulouse par défaut
    }
    
    const avgLat = stationsData.reduce((sum, s) => sum + s.lat, 0) / stationsData.length;
    const avgLon = stationsData.reduce((sum, s) => sum + s.lon, 0) / stationsData.length;
    
    return { lat: avgLat, lon: avgLon };
}

// ============================================================
// MARQUEURS DES PANORAMAS
// ============================================================

function addPanoramaMarkersToMap3D() {
    if (!map3D || !allPanoramaData) return;
    
    // Préparer les données GeoJSON
    const panoramaFeatures = [];
    const stationFeatures = [];
    
    Object.keys(allPanoramaData).forEach(stationId => {
        const panoramas = allPanoramaData[stationId];
        
        panoramas.forEach((pano, panoIndex) => {
            panoramaFeatures.push({
                type: 'Feature',
                geometry: {
                    type: 'Point',
                    coordinates: [pano.lon, pano.lat]
                },
                properties: {
                    filename: pano.filename,
                    stationId: stationId,
                    panoIndex: panoIndex,
                    altitude: pano.z || 0,
                    heading: pano.heading || 0
                }
            });
        });
    });
    
    stationsData.forEach((station, index) => {
        stationFeatures.push({
            type: 'Feature',
            geometry: {
                type: 'Point',
                coordinates: [station.lon, station.lat]
            },
            properties: {
                id: station.id,
                name: station.name,
                count: station.count,
                index: index
            }
        });
    });
    
    // Ajouter la source des panoramas
    if (!map3D.getSource('panoramas-source')) {
        map3D.addSource('panoramas-source', {
            type: 'geojson',
            data: {
                type: 'FeatureCollection',
                features: panoramaFeatures
            }
        });
        
        // Couche des points panoramas
        map3D.addLayer({
            id: 'panoramas-layer',
            type: 'circle',
            source: 'panoramas-source',
            paint: {
                'circle-radius': [
                    'interpolate', ['linear'], ['zoom'],
                    14, 4,
                    18, 8,
                    22, 12
                ],
                'circle-color': '#00ff00',
                'circle-stroke-width': 2,
                'circle-stroke-color': '#006600',
                'circle-opacity': 0.85
            }
        });
        
        // Labels des panoramas (affichés au zoom élevé)
        map3D.addLayer({
            id: 'panoramas-labels',
            type: 'symbol',
            source: 'panoramas-source',
            minzoom: 19,
            layout: {
                'text-field': ['get', 'filename'],
                'text-size': 10,
                'text-offset': [0, 1.5],
                'text-anchor': 'top',
                'text-max-width': 10
            },
            paint: {
                'text-color': '#ffffff',
                'text-halo-color': '#000000',
                'text-halo-width': 1
            }
        });
    }
    
    // Ajouter la source des stations
    if (!map3D.getSource('stations-source')) {
        map3D.addSource('stations-source', {
            type: 'geojson',
            data: {
                type: 'FeatureCollection',
                features: stationFeatures
            }
        });
        
        // Couche des stations
        map3D.addLayer({
            id: 'stations-layer',
            type: 'circle',
            source: 'stations-source',
            paint: {
                'circle-radius': [
                    'interpolate', ['linear'], ['zoom'],
                    14, 8,
                    18, 14,
                    22, 20
                ],
                'circle-color': '#e74c3c',
                'circle-stroke-width': 3,
                'circle-stroke-color': '#ffffff',
                'circle-opacity': 0.9
            }
        });
        
        // Labels des stations
        map3D.addLayer({
            id: 'stations-labels',
            type: 'symbol',
            source: 'stations-source',
            layout: {
                'text-field': ['concat', 'St. ', ['get', 'id']],
                'text-size': 12,
                'text-offset': [0, -1.8],
                'text-anchor': 'bottom',
                'text-font': ['Open Sans Bold', 'Arial Unicode MS Bold']
            },
            paint: {
                'text-color': '#ffffff',
                'text-halo-color': '#e74c3c',
                'text-halo-width': 2
            }
        });
    }
    
    // Événements de clic
    map3D.on('click', 'panoramas-layer', (e) => {
        const props = e.features[0].properties;
        const coords = e.features[0].geometry.coordinates;
        
        // Charger le panorama
        const stationIndex = stationsData.findIndex(s => s.id === props.stationId);
        if (stationIndex >= 0) {
            loadStationWithPanorama(stationIndex, props.panoIndex);
        }
        
        // Popup
        new maplibregl.Popup({ closeButton: true, maxWidth: '280px' })
            .setLngLat(coords)
            .setHTML(`
                <div class="map3d-popup">
                    <div class="map3d-popup-title">📷 ${props.filename}</div>
                    <div class="map3d-popup-info">
                        <span>Station: ${props.stationId}</span>
                        <span>Altitude: ${parseFloat(props.altitude).toFixed(2)} m</span>
                    </div>
                </div>
            `)
            .addTo(map3D);
    });
    
    map3D.on('click', 'stations-layer', (e) => {
        const props = e.features[0].properties;
        loadStation(props.index);
    });
    
    // Curseur au survol
    map3D.on('mouseenter', 'panoramas-layer', () => {
        map3D.getCanvas().style.cursor = 'pointer';
    });
    map3D.on('mouseleave', 'panoramas-layer', () => {
        map3D.getCanvas().style.cursor = '';
    });
    map3D.on('mouseenter', 'stations-layer', () => {
        map3D.getCanvas().style.cursor = 'pointer';
    });
    map3D.on('mouseleave', 'stations-layer', () => {
        map3D.getCanvas().style.cursor = '';
    });
    
    console.log(`📍 ${panoramaFeatures.length} panoramas ajoutés à la carte 3D`);
}

// ============================================================
// TRAJECTOIRE
// ============================================================

function addTrajectoryToMap3D() {
    if (!map3D || !allPanoramaData) return;
    
    const trajectoryCoords = [];
    const sortedStations = [...stationsData].sort((a, b) => a.id.localeCompare(b.id));
    
    sortedStations.forEach(station => {
        const panoramas = allPanoramaData[station.id];
        if (panoramas) {
            panoramas.forEach(pano => {
                trajectoryCoords.push([pano.lon, pano.lat]);
            });
        }
    });
    
    if (trajectoryCoords.length < 2) return;
    
    if (!map3D.getSource('trajectory-source')) {
        map3D.addSource('trajectory-source', {
            type: 'geojson',
            data: {
                type: 'Feature',
                geometry: {
                    type: 'LineString',
                    coordinates: trajectoryCoords
                }
            }
        });
        
        // Ligne de trajectoire
        map3D.addLayer({
            id: 'trajectory-line',
            type: 'line',
            source: 'trajectory-source',
            layout: {
                'line-join': 'round',
                'line-cap': 'round'
            },
            paint: {
                'line-color': '#ff6600',
                'line-width': 3,
                'line-opacity': 0.8,
                'line-dasharray': [2, 1]
            }
        }, 'panoramas-layer'); // Placer sous les panoramas
        
        console.log('🛤️ Trajectoire ajoutée');
    }
}

// ============================================================
// CÔNE DE VISION
// ============================================================

function addViewConeToMap3D() {
    if (!map3D) return;
    
    if (!map3D.getSource('viewcone-source')) {
        map3D.addSource('viewcone-source', {
            type: 'geojson',
            data: createViewConeGeoJSON3D()
        });
        
        // Remplissage du cône
        map3D.addLayer({
            id: 'viewcone-fill',
            type: 'fill',
            source: 'viewcone-source',
            paint: {
                'fill-color': '#0088ff',
                'fill-opacity': 0.35
            }
        });
        
        // Contour du cône
        map3D.addLayer({
            id: 'viewcone-outline',
            type: 'line',
            source: 'viewcone-source',
            paint: {
                'line-color': '#0066ff',
                'line-width': 2,
                'line-opacity': 0.9
            }
        });
    }
    
    // Marqueur de position actuelle
    if (!map3D.getSource('current-position-source')) {
        map3D.addSource('current-position-source', {
            type: 'geojson',
            data: {
                type: 'Feature',
                geometry: {
                    type: 'Point',
                    coordinates: [0, 0]
                }
            }
        });
        
        map3D.addLayer({
            id: 'current-position',
            type: 'circle',
            source: 'current-position-source',
            paint: {
                'circle-radius': 10,
                'circle-color': '#0066ff',
                'circle-stroke-width': 3,
                'circle-stroke-color': '#ffffff',
                'circle-opacity': 1
            }
        });
    }
}

function createViewConeGeoJSON3D() {
    const station = stationsData[currentStationIndex];
    if (!station) return { type: 'FeatureCollection', features: [] };
    
    const panoData = allPanoramaData[station.id]?.[currentPanoramaIndex];
    if (!panoData) return { type: 'FeatureCollection', features: [] };
    
    const lat = panoData.lat;
    const lon = panoData.lon;
    const heading = panoData.heading || 0;
    
    // Récupérer le yaw du viewer
    let yaw = 0;
    try {
        if (viewer && typeof viewer.getYaw === 'function') {
            yaw = viewer.getYaw();
        }
    } catch(e) {}
    
    const totalAngle = heading + yaw;
    const coneLength = 0.0004; // ~40m
    const coneAngle = 45;
    
    const centerRad = (90 - totalAngle) * Math.PI / 180;
    const leftRad = (90 - totalAngle + coneAngle) * Math.PI / 180;
    const rightRad = (90 - totalAngle - coneAngle) * Math.PI / 180;
    
    const cosLat = Math.cos(lat * Math.PI / 180);
    
    const leftPoint = [
        lon + coneLength * Math.cos(leftRad) / cosLat,
        lat + coneLength * Math.sin(leftRad)
    ];
    const rightPoint = [
        lon + coneLength * Math.cos(rightRad) / cosLat,
        lat + coneLength * Math.sin(rightRad)
    ];
    
    return {
        type: 'FeatureCollection',
        features: [{
            type: 'Feature',
            geometry: {
                type: 'Polygon',
                coordinates: [[
                    [lon, lat],
                    leftPoint,
                    rightPoint,
                    [lon, lat]
                ]]
            }
        }]
    };
}

function updateMap3DViewCone() {
    if (!map3D) return;
    
    const station = stationsData[currentStationIndex];
    if (!station) return;
    
    const panoData = allPanoramaData[station.id]?.[currentPanoramaIndex];
    if (!panoData) return;
    
    // Mettre à jour le cône
    const coneSource = map3D.getSource('viewcone-source');
    if (coneSource) {
        coneSource.setData(createViewConeGeoJSON3D());
    }
    
    // Mettre à jour le marqueur de position
    const posSource = map3D.getSource('current-position-source');
    if (posSource) {
        posSource.setData({
            type: 'Feature',
            geometry: {
                type: 'Point',
                coordinates: [panoData.lon, panoData.lat]
            }
        });
    }
}

// ============================================================
// HEATMAP NUAGE DE POINTS
// ============================================================

function addPointCloudHeatmap() {
    if (!map3D || !window.appPointcloudData) return;
    
    const points = window.appPointcloudData;
    const pointFeatures = [];
    
    // Échantillonner pour la performance
    const sampleRate = Math.max(1, Math.floor(points.length / 30000));
    
    for (let i = 0; i < points.length; i += sampleRate) {
        const point = points[i];
        const wgs = lambertCC43ToWGS84(point.x, point.y);
        
        pointFeatures.push({
            type: 'Feature',
            geometry: {
                type: 'Point',
                coordinates: [wgs.lon, wgs.lat]
            },
            properties: {
                z: point.z || 0
            }
        });
    }
    
    if (!map3D.getSource('pointcloud-source')) {
        map3D.addSource('pointcloud-source', {
            type: 'geojson',
            data: {
                type: 'FeatureCollection',
                features: pointFeatures
            }
        });
        
        // Couche heatmap
        map3D.addLayer({
            id: 'pointcloud-heatmap',
            type: 'heatmap',
            source: 'pointcloud-source',
            paint: {
                'heatmap-weight': 1,
                'heatmap-intensity': [
                    'interpolate', ['linear'], ['zoom'],
                    14, 0.5,
                    22, 3
                ],
                'heatmap-color': [
                    'interpolate', ['linear'], ['heatmap-density'],
                    0, 'rgba(0,0,255,0)',
                    0.2, 'royalblue',
                    0.4, 'cyan',
                    0.6, 'lime',
                    0.8, 'yellow',
                    1, 'red'
                ],
                'heatmap-radius': [
                    'interpolate', ['linear'], ['zoom'],
                    14, 3,
                    22, 15
                ],
                'heatmap-opacity': 0.6
            }
        }, 'trajectory-line');
        
        console.log(`☁️ Heatmap nuage de points: ${pointFeatures.length} points`);
    }
}

// ============================================================
// CONTRÔLES
// ============================================================

function toggleMap3DView() {
    if (!map3D) return;
    
    if (map3DViewMode === '2d') {
        map3D.easeTo({
            pitch: 60,
            bearing: map3D.getBearing(),
            duration: 1000
        });
        map3DViewMode = '3d';
    } else {
        map3D.easeTo({
            pitch: 0,
            bearing: 0,
            duration: 1000
        });
        map3DViewMode = '2d';
    }
    
    const btn = document.getElementById('btn-toggle-3d-view');
    if (btn) {
        btn.innerHTML = map3DViewMode === '3d' ? '📍 Vue 2D' : '🏔️ Vue 3D';
        btn.classList.toggle('active', map3DViewMode === '3d');
    }
}

function changeMap3DStyle(styleKey) {
    if (!map3D || !FREE_MAP_STYLES[styleKey]) return;
    
    const newStyle = FREE_MAP_STYLES[styleKey].style;
    
    // Sauvegarder les sources et couches personnalisées
    const customSources = ['panoramas-source', 'stations-source', 'trajectory-source', 'viewcone-source', 'current-position-source', 'pointcloud-source'];
    const savedData = {};
    
    customSources.forEach(sourceId => {
        const source = map3D.getSource(sourceId);
        if (source && source._data) {
            savedData[sourceId] = source._data;
        }
    });
    
    map3D.setStyle(newStyle);
    
    map3D.once('style.load', () => {
        // Réajouter les couches
        addPanoramaMarkersToMap3D();
        addTrajectoryToMap3D();
        addViewConeToMap3D();
        if (window.appPointcloudData) {
            addPointCloudHeatmap();
        }
        updateMap3DViewCone();
    });
}

function flyToCurrentPanorama3D() {
    if (!map3D) return;
    
    const station = stationsData[currentStationIndex];
    if (!station) return;
    
    const panoData = allPanoramaData[station.id]?.[currentPanoramaIndex];
    if (!panoData) return;
    
    map3D.flyTo({
        center: [panoData.lon, panoData.lat],
        zoom: 19,
        pitch: 60,
        bearing: panoData.heading || 0,
        duration: 1500
    });
}

function fitMap3DToBounds() {
    if (!map3D || !stationsData || stationsData.length === 0) return;
    
    const bounds = new maplibregl.LngLatBounds();
    
    Object.keys(allPanoramaData).forEach(stationId => {
        allPanoramaData[stationId].forEach(pano => {
            bounds.extend([pano.lon, pano.lat]);
        });
    });
    
    map3D.fitBounds(bounds, {
        padding: 50,
        duration: 1000
    });
}

function rotateMap3D() {
    if (!map3D) return;
    
    const currentBearing = map3D.getBearing();
    map3D.easeTo({
        bearing: currentBearing + 90,
        duration: 1000
    });
}

// ============================================================
// SYNCHRONISATION AVEC PANNELLUM
// ============================================================

function setupMap3DSync() {
    if (!viewer || !map3D) return;
    
    let syncInterval = null;
    
    viewer.on('mousedown', () => {
        if (syncInterval) clearInterval(syncInterval);
        syncInterval = setInterval(updateMap3DViewCone, 50);
    });
    
    viewer.on('mouseup', () => {
        if (syncInterval) {
            clearInterval(syncInterval);
            syncInterval = null;
        }
        updateMap3DViewCone();
    });
    
    viewer.on('touchstart', () => {
        if (syncInterval) clearInterval(syncInterval);
        syncInterval = setInterval(updateMap3DViewCone, 50);
    });
    
    viewer.on('touchend', () => {
        if (syncInterval) {
            clearInterval(syncInterval);
            syncInterval = null;
        }
        updateMap3DViewCone();
    });
    
    console.log('🔄 Synchronisation carte 3D ↔ Pannellum activée');
}

// ============================================================
// CONVERSION LAMBERT CC43 → WGS84
// ============================================================

function lambertCC43ToWGS84(x, y) {
    const e = 0.0818191910428;
    const n = 0.7289686274;
    const c = 4311679.0;
    const xs = 1700000.0;
    const ys = 3200000.0;
    const lon0 = 3.0;
    const lat0 = 43.0;
    
    const sinLat0 = Math.sin(lat0 * Math.PI / 180);
    const L0 = Math.log(Math.tan(Math.PI / 4 + lat0 * Math.PI / 360) * 
               Math.pow((1 - e * sinLat0) / (1 + e * sinLat0), e / 2));
    const R0 = c * Math.exp(-n * L0);
    
    const dx = x - xs;
    const dy = R0 - (y - ys);
    
    const R = Math.sqrt(dx * dx + dy * dy);
    const gamma = Math.atan2(dx, dy);
    
    const L = -Math.log(R / c) / n;
    const lon = gamma / n + lon0 * Math.PI / 180;
    
    let lat = 2 * Math.atan(Math.exp(L)) - Math.PI / 2;
    for (let i = 0; i < 10; i++) {
        const sinLat = Math.sin(lat);
        const newLat = 2 * Math.atan(
            Math.pow((1 + e * sinLat) / (1 - e * sinLat), e / 2) * Math.exp(L)
        ) - Math.PI / 2;
        if (Math.abs(newLat - lat) < 1e-11) break;
        lat = newLat;
    }
    
    return {
        lat: lat * 180 / Math.PI,
        lon: lon * 180 / Math.PI
    };
}

// ============================================================
// EXPORT DES FONCTIONS
// ============================================================

window.initMap3D = initMap3D;
window.toggleMap3DView = toggleMap3DView;
window.changeMap3DStyle = changeMap3DStyle;
window.flyToCurrentPanorama3D = flyToCurrentPanorama3D;
window.fitMap3DToBounds = fitMap3DToBounds;
window.rotateMap3D = rotateMap3D;
window.updateMap3DViewCone = updateMap3DViewCone;
window.setupMap3DSync = setupMap3DSync;
window.FREE_MAP_STYLES = FREE_MAP_STYLES;