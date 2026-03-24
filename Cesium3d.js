// ============================================================
// cesium3d.js - Visualisation 3D avancée avec CesiumJS
// Google Photorealistic 3D Tiles + Globe 3D
// VERSION CORRIGÉE - Optimisations performances
// ============================================================

// Variables globales Cesium
let cesiumViewer = null;
let cesiumEntities = {
    panoramas: [],
    stations: [],
    trajectory: null,
    viewCone: null,
    currentPosition: null,
    hotspotLines: []
};
let cesiumInitialized = false;
let cesiumTerrainEnabled = true;
let googleTilesEnabled = false;
let googleTileset = null;
let osmBuildingsTileset = null;
let cesiumLoading = false;

// Token Cesium Ion par défaut (demo)
let CESIUM_ION_TOKEN = '';

// IDs des assets Cesium Ion
const CESIUM_ASSETS = {
    GOOGLE_3D_TILES: 2275207,
    OSM_BUILDINGS: 96188,
    BING_AERIAL: 2,
    CESIUM_WORLD_TERRAIN: 1
};

// ============================================================
// INITIALISATION CESIUM - OPTIMISÉE
// ============================================================

async function initCesium3D(containerId = 'cesium-container') {
    // Éviter les initialisations multiples
    if (cesiumLoading) {
        console.log('⏳ Cesium déjà en cours de chargement...');
        return;
    }
    
    if (cesiumViewer) {
        console.log('✅ Cesium déjà initialisé');
        return cesiumViewer;
    }
    
    cesiumLoading = true;
    console.log('🌍 Initialisation de CesiumJS...');
    updateCesiumStatus('loading');
    
    // Vérifier et configurer le token
    if (!CESIUM_ION_TOKEN) {
        // Token de démonstration Cesium
        CESIUM_ION_TOKEN = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJqdGkiOiJlYWE1OWUxNy1mMWZiLTQzYjYtYTQ0OS1kMWFjYmFkNjc5YzciLCJpZCI6NTc1MzksImlhdCI6MTYyMjY0NDE4Mn0.XcKpgANiY19MC4bdFUXMVEBToBmqS8kuYpUlxJHYZxk';
    }
    
    try {
        Cesium.Ion.defaultAccessToken = CESIUM_ION_TOKEN;
    } catch (e) {
        console.warn('Token Cesium non valide:', e);
    }
    
    const center = calculateCesiumCenter();
    
    try {
        // Créer le viewer avec configuration minimale pour éviter les blocages
        cesiumViewer = new Cesium.Viewer(containerId, {
            animation: false,
            timeline: false,
            baseLayerPicker: false,
            geocoder: false,
            homeButton: true,
            sceneModePicker: true,
            navigationHelpButton: false,
            fullscreenButton: true,
            vrButton: false,
            selectionIndicator: true,
            infoBox: false,
            shadows: false,
            shouldAnimate: false,
            requestRenderMode: true,
            maximumRenderTimeChange: Infinity,
            terrainProvider: new Cesium.EllipsoidTerrainProvider(),
            imageryProvider: new Cesium.OpenStreetMapImageryProvider({
                url: 'https://tile.openstreetmap.org/'
            })
        });
        
        // Masquer les crédits
        if (cesiumViewer.cesiumWidget.creditContainer) {
            cesiumViewer.cesiumWidget.creditContainer.style.display = 'none';
        }
        
        // Optimisations de base
        setupSceneOptimizations();
        
        // Voler vers la zone
        flyToDataArea(center);
        
        // Ajouter les données immédiatement
        addCesiumPanoramaPoints();
        addCesiumTrajectory();
        addCesiumHotspotConnections();
        addCesiumViewCone();
        
        // Configurer les événements
        setupCesiumClickHandler();
        
        cesiumInitialized = true;
        cesiumLoading = false;
        
        console.log('✅ CesiumJS initialisé (mode basique)');
        updateCesiumStatus('ready-basic');
        
        // Charger Google 3D Tiles en arrière-plan après un délai
        setTimeout(() => {
            tryLoadGoogle3DTiles();
        }, 2000);
        
    } catch (error) {
        console.error('❌ Erreur initialisation Cesium:', error);
        cesiumLoading = false;
        showCesiumError(containerId, error);
        updateCesiumStatus('error');
    }
    
    return cesiumViewer;
}

// ============================================================
// GOOGLE PHOTOREALISTIC 3D TILES - CHARGEMENT ASYNCHRONE
// ============================================================

async function tryLoadGoogle3DTiles() {
    if (!cesiumViewer || googleTileset) return;
    
    console.log('🏙️ Tentative de chargement Google 3D Tiles...');
    
    try {
        // Vérifier que le token est valide
        if (!CESIUM_ION_TOKEN || CESIUM_ION_TOKEN.length < 50) {
            console.warn('⚠️ Token Cesium Ion non configuré');
            updateCesiumStatus('ready-no-token');
            return;
        }
        
        Cesium.Ion.defaultAccessToken = CESIUM_ION_TOKEN;
        
        // Charger avec timeout
        const loadPromise = Cesium.Cesium3DTileset.fromIonAssetId(CESIUM_ASSETS.GOOGLE_3D_TILES);
        const timeoutPromise = new Promise((_, reject) => 
            setTimeout(() => reject(new Error('Timeout')), 15000)
        );
        
        googleTileset = await Promise.race([loadPromise, timeoutPromise]);
        
        // Configuration pour performances
        googleTileset.maximumScreenSpaceError = 16;
        googleTileset.preloadWhenHidden = false;
        googleTileset.preferLeaves = true;
        googleTileset.skipLevelOfDetail = true;
        googleTileset.dynamicScreenSpaceError = true;
        googleTileset.dynamicScreenSpaceErrorDensity = 0.00278;
        googleTileset.dynamicScreenSpaceErrorFactor = 4.0;
        googleTileset.show = true;
        
        cesiumViewer.scene.primitives.add(googleTileset);
        
        // Supprimer l'imagerie de base (Google 3D inclut les textures)
        cesiumViewer.imageryLayers.removeAll();
        
        googleTilesEnabled = true;
        console.log('✅ Google 3D Tiles chargé');
        updateCesiumStatus('ready');
        updateGoogleTilesButton(true);
        
    } catch (error) {
        console.warn('⚠️ Google 3D Tiles non disponible:', error.message);
        googleTilesEnabled = false;
        googleTileset = null;
        updateGoogleTilesButton(false);
        updateCesiumStatus('ready-basic');
    }
}

async function loadOSMBuildings() {
    if (!cesiumViewer || osmBuildingsTileset) return;
    
    try {
        console.log('🏢 Chargement OSM Buildings...');
        osmBuildingsTileset = await Cesium.Cesium3DTileset.fromIonAssetId(CESIUM_ASSETS.OSM_BUILDINGS);
        osmBuildingsTileset.maximumScreenSpaceError = 16;
        cesiumViewer.scene.primitives.add(osmBuildingsTileset);
        console.log('✅ OSM Buildings chargé');
    } catch (error) {
        console.warn('⚠️ OSM Buildings non disponible');
    }
}

function toggleGoogle3DTiles() {
    if (!cesiumViewer) return;
    
    if (!googleTileset) {
        // Essayer de charger si pas encore fait
        updateCesiumStatus('loading');
        tryLoadGoogle3DTiles();
        return;
    }
    
    googleTilesEnabled = !googleTilesEnabled;
    googleTileset.show = googleTilesEnabled;
    
    updateGoogleTilesButton(googleTilesEnabled);
    
    if (!googleTilesEnabled && cesiumViewer.imageryLayers.length === 0) {
        addSatelliteImagery();
    } else if (googleTilesEnabled) {
        cesiumViewer.imageryLayers.removeAll();
    }
}

function updateGoogleTilesButton(enabled) {
    const btn = document.getElementById('btn-cesium-google3d');
    if (btn) {
        btn.classList.toggle('active', enabled);
        btn.textContent = enabled ? '🏙️ 3D: ON' : '🏙️ 3D: OFF';
    }
}

// ============================================================
// TERRAIN CESIUM WORLD
// ============================================================

async function loadCesiumTerrain() {
    if (!cesiumViewer) return;
    
    try {
        const terrain = await Cesium.CesiumTerrainProvider.fromIonAssetId(
            CESIUM_ASSETS.CESIUM_WORLD_TERRAIN,
            { requestWaterMask: false, requestVertexNormals: false }
        );
        cesiumViewer.terrainProvider = terrain;
        cesiumTerrainEnabled = true;
        console.log('⛰️ Terrain chargé');
    } catch (error) {
        console.warn('⚠️ Terrain non disponible');
        cesiumViewer.terrainProvider = new Cesium.EllipsoidTerrainProvider();
    }
}

function toggleCesiumTerrain() {
    if (!cesiumViewer) return;
    
    cesiumTerrainEnabled = !cesiumTerrainEnabled;
    
    if (cesiumTerrainEnabled) {
        loadCesiumTerrain();
    } else {
        cesiumViewer.terrainProvider = new Cesium.EllipsoidTerrainProvider();
    }
    
    const btn = document.getElementById('btn-cesium-terrain');
    if (btn) {
        btn.classList.toggle('active', cesiumTerrainEnabled);
    }
}

// ============================================================
// IMAGERIE SATELLITE (FALLBACK)
// ============================================================

function addSatelliteImagery() {
    if (!cesiumViewer) return;
    
    if (cesiumViewer.imageryLayers.length > 0) return;
    
    try {
        // Utiliser ESRI World Imagery (gratuit)
        const esriImagery = new Cesium.ArcGisMapServerImageryProvider({
            url: 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer'
        });
        cesiumViewer.imageryLayers.addImageryProvider(esriImagery);
    } catch (e) {
        // Fallback OSM
        const osmImagery = new Cesium.OpenStreetMapImageryProvider({
            url: 'https://tile.openstreetmap.org/'
        });
        cesiumViewer.imageryLayers.addImageryProvider(osmImagery);
    }
}

// ============================================================
// OPTIMISATIONS DE LA SCÈNE
// ============================================================

function setupSceneOptimizations() {
    if (!cesiumViewer) return;
    
    const scene = cesiumViewer.scene;
    
    // Activer le brouillard pour les performances
    scene.fog.enabled = true;
    scene.fog.density = 0.0001;
    scene.fog.screenSpaceErrorFactor = 2.0;
    
    // Optimiser le globe
    scene.globe.enableLighting = false;
    scene.globe.depthTestAgainstTerrain = true;
    scene.globe.maximumScreenSpaceError = 2;
    
    // Ciel et atmosphère
    scene.skyAtmosphere.show = true;
    
    // Antialiasing
    if (scene.postProcessStages && scene.postProcessStages.fxaa) {
        scene.postProcessStages.fxaa.enabled = true;
    }
    
    // Cache des tuiles
    scene.globe.tileCacheSize = 1000;
    
    // Mode de rendu optimisé
    scene.requestRenderMode = true;
    scene.maximumRenderTimeChange = 0.0;
    
    console.log('⚙️ Optimisations de scène appliquées');
}

// ============================================================
// NAVIGATION ET VOL
// ============================================================

function calculateCesiumCenter() {
    const valid = (typeof panoramasData !== 'undefined' ? panoramasData : [])
        .filter(p => !isNaN(p.lat) && !isNaN(p.lon));
    if (valid.length === 0) {
        return { lat: 43.6, lon: 3.88, alt: 0 };
    }

    let minLat = Infinity, maxLat = -Infinity;
    let minLon = Infinity, maxLon = -Infinity;
    let avgAlt = 0;

    valid.forEach(pano => {
        minLat = Math.min(minLat, pano.lat);
        maxLat = Math.max(maxLat, pano.lat);
        minLon = Math.min(minLon, pano.lon);
        maxLon = Math.max(maxLon, pano.lon);
        avgAlt += pano.z || 0;
    });

    return {
        lat: (minLat + maxLat) / 2,
        lon: (minLon + maxLon) / 2,
        alt: avgAlt / valid.length,
        bounds: { minLat, maxLat, minLon, maxLon }
    };
}

function flyToDataArea(center) {
    if (!cesiumViewer) return;
    
    // Vue oblique à 45° pour bien voir les bâtiments 3D
    // Altitude de caméra adaptée à la zone
    cesiumViewer.camera.flyTo({
        destination: Cesium.Cartesian3.fromDegrees(
            center.lon,
            center.lat - 0.002, // Décalage pour la vue oblique
            200 // Altitude caméra : 200m au-dessus du sol
        ),
        orientation: {
            heading: Cesium.Math.toRadians(0),      // Nord
            pitch: Cesium.Math.toRadians(-35),       // 35° vers le bas
            roll: 0
        },
        duration: 2.5
    });
}

function flyToCesiumPanorama() {
    if (!cesiumViewer) return;

    const idx = typeof currentPanoIndex !== 'undefined' ? currentPanoIndex : 0;
    const panoData = panoramasData?.[idx];
    if (!panoData) return;

    cesiumViewer.camera.flyTo({
        destination: Cesium.Cartesian3.fromDegrees(
            panoData.lon,
            panoData.lat - 0.0003,
            50
        ),
        orientation: {
            heading: Cesium.Math.toRadians(panoData.heading || 0),
            pitch: Cesium.Math.toRadians(-30),
            roll: 0
        },
        duration: 1.5
    });
}

function fitCesiumToAllData() {
    if (!cesiumViewer || !panoramasData || panoramasData.length === 0) return;

    const positions = [];
    panoramasData.forEach(pano => {
        if (!isNaN(pano.lat) && !isNaN(pano.lon))
            positions.push(Cesium.Cartesian3.fromDegrees(pano.lon, pano.lat));
    });
    
    if (positions.length > 0) {
        cesiumViewer.camera.flyToBoundingSphere(
            Cesium.BoundingSphere.fromPoints(positions),
            {
                duration: 2,
                offset: new Cesium.HeadingPitchRange(0, Cesium.Math.toRadians(-45), 0)
            }
        );
    }
}

// ============================================================
// MARQUEURS DES PANORAMAS
// ============================================================

function addCesiumPanoramaPoints() {
    if (!cesiumViewer || !panoramasData || panoramasData.length === 0) return;

    // Supprimer les anciennes entités
    cesiumEntities.panoramas.forEach(e => cesiumViewer.entities.remove(e));
    cesiumEntities.panoramas = [];
    cesiumEntities.stations.forEach(e => cesiumViewer.entities.remove(e));
    cesiumEntities.stations = [];

    const activePanoIdx = typeof currentPanoIndex !== 'undefined' ? currentPanoIndex : 0;

    panoramasData.forEach((pano, idx) => {
        if (isNaN(pano.lat) || isNaN(pano.lon)) return;

        const isActive = idx === activePanoIdx;
        const fc = (typeof getFloorColor === 'function')
            ? getFloorColor(pano.floor ?? 0)
            : { fill: '#00e676', border: '#00c853' };

        const pointColor   = isActive
            ? Cesium.Color.fromCssColorString('#ff4400')
            : Cesium.Color.fromCssColorString(fc.fill);
        const outlineColor = isActive
            ? Cesium.Color.WHITE
            : Cesium.Color.fromCssColorString(fc.border);
        const pixelSize    = isActive ? 16 : 11;
        const outlineWidth = isActive ? 3 : 2;

        const entityDef = {
            name: pano.filename,
            position: Cesium.Cartesian3.fromDegrees(pano.lon, pano.lat),
            point: {
                pixelSize,
                color: pointColor,
                outlineColor,
                outlineWidth,
                heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
                disableDepthTestDistance: Number.POSITIVE_INFINITY
            },
            properties: {
                type: 'panorama',
                panoIndex: idx,
                filename: pano.filename
            }
        };
        // Label uniquement sur le panorama actif (les milliers de labels gèlent le GPU)
        if (isActive) {
            entityDef.label = {
                text: pano.filename,
                font: 'bold 12px sans-serif',
                fillColor: Cesium.Color.WHITE,
                outlineColor: Cesium.Color.BLACK,
                outlineWidth: 2,
                style: Cesium.LabelStyle.FILL_AND_OUTLINE,
                verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
                pixelOffset: new Cesium.Cartesian2(0, -16),
                heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
                disableDepthTestDistance: Number.POSITIVE_INFINITY
            };
        }
        const entity = cesiumViewer.entities.add(entityDef);

        cesiumEntities.panoramas.push(entity);
    });

    console.log(`📍 ${cesiumEntities.panoramas.length} panoramas ajoutés (collés au sol)`);
}

/**
 * Met à jour la couleur du marqueur actif dans Cesium sans tout recréer.
 * Appelé depuis loadPanoramaByIndex() dans app.js.
 */
function updateCesiumActiveMarker(index) {
    if (!cesiumViewer || cesiumEntities.panoramas.length === 0) return;

    cesiumEntities.panoramas.forEach((entity, i) => {
        const pano = panoramasData?.[i];
        if (!pano) return;

        const isActive = i === index;
        const fc = (typeof getFloorColor === 'function')
            ? getFloorColor(pano.floor ?? 0)
            : { fill: '#00e676', border: '#00c853' };

        entity.point.color        = isActive
            ? Cesium.Color.fromCssColorString('#ff4400')
            : Cesium.Color.fromCssColorString(fc.fill);
        entity.point.outlineColor = isActive
            ? Cesium.Color.WHITE
            : Cesium.Color.fromCssColorString(fc.border);
        entity.point.pixelSize    = isActive ? 16 : 11;
        entity.point.outlineWidth = isActive ? 3 : 2;

        // Afficher le label uniquement sur le pano actif
        if (isActive) {
            if (!entity.label) {
                entity.label = new Cesium.LabelGraphics({
                    text: pano.filename,
                    font: 'bold 12px sans-serif',
                    fillColor: Cesium.Color.WHITE,
                    outlineColor: Cesium.Color.BLACK,
                    outlineWidth: 2,
                    style: Cesium.LabelStyle.FILL_AND_OUTLINE,
                    verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
                    pixelOffset: new Cesium.Cartesian2(0, -16),
                    heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
                    disableDepthTestDistance: Number.POSITIVE_INFINITY
                });
            } else {
                entity.label.show = true;
                entity.label.text = pano.filename;
            }
        } else if (entity.label) {
            entity.label.show = false;
        }
    });

    cesiumViewer.scene.requestRender();
}

/**
 * Dessine les connexions hotspot PERSONNALISÉES entre panoramas sur le globe Cesium.
 * Les connexions séquentielles (prev→next) sont déjà représentées par la trajectoire
 * et ne sont PAS recréées ici pour éviter les N-1 entités qui gèlent le navigateur.
 */
function addCesiumHotspotConnections() {
    if (!cesiumViewer || !panoramasData || panoramasData.length === 0) return;

    // Supprimer les lignes existantes
    cesiumEntities.hotspotLines.forEach(e => cesiumViewer.entities.remove(e));
    cesiumEntities.hotspotLines = [];

    // Index filename → index
    const filenameIndex = new Map(panoramasData.map((p, i) => [p.filename, i]));
    // Éviter les doublons (A→B et B→A)
    const seen = new Set();

    panoramasData.forEach((pano, idx) => {
        if (isNaN(pano.lat) || isNaN(pano.lon)) return;
        if (!Array.isArray(pano.hotspots)) return;

        pano.hotspots.forEach(hs => {
            const target = hs.targetFilename || hs.target || hs.filename;
            if (!target) return;
            const targetIdx = filenameIndex.get(target);
            if (targetIdx === undefined || targetIdx === idx) return;

            const key = [Math.min(idx, targetIdx), Math.max(idx, targetIdx)].join('-');
            if (seen.has(key)) return;
            seen.add(key);

            const tgt = panoramasData[targetIdx];
            if (isNaN(tgt.lat) || isNaN(tgt.lon)) return;

            const arrow = cesiumViewer.entities.add({
                polyline: {
                    positions: Cesium.Cartesian3.fromDegreesArray([
                        pano.lon, pano.lat,
                        tgt.lon,  tgt.lat
                    ]),
                    width: 4,
                    material: new Cesium.PolylineArrowMaterialProperty(
                        Cesium.Color.YELLOW.withAlpha(0.85)
                    ),
                    clampToGround: true
                }
            });
            cesiumEntities.hotspotLines.push(arrow);
        });
    });

    console.log(`🔗 ${cesiumEntities.hotspotLines.length} connexions hotspot personnalisées ajoutées`);
}

function createStationIcon(stationId) {
    const canvas = document.createElement('canvas');
    canvas.width = 44;
    canvas.height = 44;
    const ctx = canvas.getContext('2d');
    
    // Ombre
    ctx.shadowColor = 'rgba(0,0,0,0.5)';
    ctx.shadowBlur = 4;
    ctx.shadowOffsetY = 2;
    
    // Cercle rouge
    ctx.beginPath();
    ctx.arc(22, 22, 18, 0, Math.PI * 2);
    ctx.fillStyle = '#e74c3c';
    ctx.fill();
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 3;
    ctx.stroke();
    
    // Texte
    ctx.shadowBlur = 0;
    ctx.fillStyle = '#ffffff';
    ctx.font = 'bold 11px Arial';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('St', 22, 16);
    ctx.font = 'bold 12px Arial';
    ctx.fillText(stationId.slice(-2), 22, 28);
    
    return canvas.toDataURL();
}

// ============================================================
// TRAJECTOIRE
// ============================================================

function addCesiumTrajectory() {
    if (!cesiumViewer || !panoramasData || panoramasData.length === 0) return;

    if (cesiumEntities.trajectory) {
        cesiumViewer.entities.remove(cesiumEntities.trajectory);
    }

    const positions = panoramasData
        .filter(p => !isNaN(p.lat) && !isNaN(p.lon))
        .map(p => Cesium.Cartesian3.fromDegrees(p.lon, p.lat));

    if (positions.length < 2) return;
    
    cesiumEntities.trajectory = cesiumViewer.entities.add({
        name: 'Trajectoire MMS',
        polyline: {
            positions: positions,
            width: 5,
            material: new Cesium.PolylineGlowMaterialProperty({
                glowPower: 0.3,
                color: Cesium.Color.ORANGE
            }),
            clampToGround: true // IMPORTANT: coller au sol
        }
    });
    
    console.log('🛤️ Trajectoire ajoutée (collée au sol)');
}

// ============================================================
// CÔNE DE VISION
// ============================================================

function addCesiumViewCone() {
    if (!cesiumViewer) return;
    updateCesiumViewCone();
}

function updateCesiumViewCone() {
    if (!cesiumViewer) return;

    const idx = typeof currentPanoIndex !== 'undefined' ? currentPanoIndex : 0;
    const panoData = panoramasData?.[idx];
    if (!panoData || isNaN(panoData.lat) || isNaN(panoData.lon)) return;
    
    // Supprimer les anciens
    if (cesiumEntities.viewCone) {
        cesiumViewer.entities.remove(cesiumEntities.viewCone);
    }
    if (cesiumEntities.currentPosition) {
        cesiumViewer.entities.remove(cesiumEntities.currentPosition);
    }
    
    const lat = panoData.lat;
    const lon = panoData.lon;
    const heading = panoData.heading || 0;
    
    let yaw = 0;
    try {
        if (viewer && typeof viewer.getYaw === 'function') {
            yaw = viewer.getYaw();
        }
    } catch(e) {}
    
    const totalAngle = heading + yaw;
    const coneLength = 0.0003; // ~30m
    const coneAngle = 45;
    
    const leftRad = (90 - totalAngle + coneAngle) * Math.PI / 180;
    const rightRad = (90 - totalAngle - coneAngle) * Math.PI / 180;
    
    const cosLat = Math.cos(lat * Math.PI / 180);
    
    const leftLon = lon + coneLength * Math.cos(leftRad) / cosLat;
    const leftLat = lat + coneLength * Math.sin(leftRad);
    const rightLon = lon + coneLength * Math.cos(rightRad) / cosLat;
    const rightLat = lat + coneLength * Math.sin(rightRad);
    
    // Cône de vision - COLLÉ AU SOL
    cesiumEntities.viewCone = cesiumViewer.entities.add({
        name: 'Direction de vue',
        polygon: {
            hierarchy: Cesium.Cartesian3.fromDegreesArray([
                lon, lat,
                leftLon, leftLat,
                rightLon, rightLat
            ]),
            material: Cesium.Color.DODGERBLUE.withAlpha(0.5),
            outline: true,
            outlineColor: Cesium.Color.BLUE,
            outlineWidth: 2,
            classificationType: Cesium.ClassificationType.BOTH // Dessiner sur le terrain et les bâtiments
        }
    });
    
    // Position actuelle - COLLÉE AU SOL
    cesiumEntities.currentPosition = cesiumViewer.entities.add({
        name: 'Position actuelle',
        position: Cesium.Cartesian3.fromDegrees(lon, lat),
        point: {
            pixelSize: 18,
            color: Cesium.Color.DODGERBLUE,
            outlineColor: Cesium.Color.WHITE,
            outlineWidth: 3,
            heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
            disableDepthTestDistance: Number.POSITIVE_INFINITY
        }
    });
}

// ============================================================
// GESTION DES CLICS
// ============================================================

function setupCesiumClickHandler() {
    if (!cesiumViewer) return;
    
    const handler = new Cesium.ScreenSpaceEventHandler(cesiumViewer.scene.canvas);
    
    handler.setInputAction((click) => {
        const pickedObject = cesiumViewer.scene.pick(click.position);

        if (Cesium.defined(pickedObject) && pickedObject.id && pickedObject.id.properties) {
            const props = pickedObject.id.properties;

            if (props.type && props.type.getValue() === 'panorama') {
                const panoIndex = props.panoIndex.getValue();
                loadPanoramaByIndex(panoIndex);
                document.getElementById('view-panorama')?.click();
            }
        }
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK);
}

// ============================================================
// MODES DE VUE
// ============================================================

function setCesiumView(mode) {
    if (!cesiumViewer) return;
    
    switch(mode) {
        case '3d':
            cesiumViewer.scene.mode = Cesium.SceneMode.SCENE3D;
            break;
        case '2d':
            cesiumViewer.scene.mode = Cesium.SceneMode.SCENE2D;
            break;
        case 'columbus':
            cesiumViewer.scene.mode = Cesium.SceneMode.COLUMBUS_VIEW;
            break;
    }
}

// ============================================================
// STATUT ET ERREURS
// ============================================================

function updateCesiumStatus(status) {
    const indicator = document.getElementById('cesium-status-indicator');
    if (!indicator) return;
    
    const statusMessages = {
        'loading': '<span class="status-loading">⏳ Chargement...</span>',
        'ready': '<span class="status-ready">✅ Google 3D Tiles actif</span>',
        'ready-basic': '<span class="status-ready">✅ Mode basique (OSM)</span>',
        'ready-no-token': '<span class="status-warning">⚠️ Token requis pour 3D</span>',
        'error': '<span class="status-error">❌ Erreur</span>'
    };
    
    indicator.innerHTML = statusMessages[status] || statusMessages['ready-basic'];
}

function showCesiumError(containerId, error) {
    const container = document.getElementById(containerId);
    if (!container) return;
    
    container.innerHTML = `
        <div class="cesium-error">
            <div class="cesium-error-icon">⚠️</div>
            <h3>Erreur de chargement</h3>
            <p>${error.message || 'Erreur inconnue'}</p>
            <button onclick="location.reload()" class="cesium-retry-btn">
                🔄 Rafraîchir la page
            </button>
        </div>
    `;
}

// ============================================================
// TOKEN CESIUM ION - CORRIGÉ
// ============================================================

function setCesiumToken(token) {
    if (!token || token.length < 50) {
        alert('Token invalide. Le token Cesium Ion doit contenir au moins 50 caractères.');
        return false;
    }
    
    console.log('🔑 Application du nouveau token...');
    CESIUM_ION_TOKEN = token.trim();
    
    try {
        Cesium.Ion.defaultAccessToken = CESIUM_ION_TOKEN;
        
        // Si Google 3D Tiles n'est pas chargé, essayer maintenant
        if (!googleTileset && cesiumViewer) {
            updateCesiumStatus('loading');
            setTimeout(() => {
                tryLoadGoogle3DTiles();
            }, 500);
        }
        
        console.log('✅ Token appliqué');
        return true;
        
    } catch (e) {
        console.error('❌ Erreur token:', e);
        alert('Erreur lors de l\'application du token.');
        return false;
    }
}

// ============================================================
// SYNCHRONISATION PANNELLUM
// ============================================================

function setupCesiumPannellumSync() {
    if (!viewer || !cesiumViewer) return;
    
    let syncInterval = null;
    
    viewer.on('mousedown', () => {
        if (syncInterval) clearInterval(syncInterval);
        syncInterval = setInterval(updateCesiumViewCone, 50);
    });
    
    viewer.on('mouseup', () => {
        if (syncInterval) {
            clearInterval(syncInterval);
            syncInterval = null;
        }
        updateCesiumViewCone();
    });
    
    viewer.on('touchstart', () => {
        if (syncInterval) clearInterval(syncInterval);
        syncInterval = setInterval(updateCesiumViewCone, 50);
    });
    
    viewer.on('touchend', () => {
        if (syncInterval) {
            clearInterval(syncInterval);
            syncInterval = null;
        }
        updateCesiumViewCone();
    });
    
    console.log('🔄 Synchronisation Cesium ↔ Pannellum activée');
}

// ============================================================
// EXPORT DES FONCTIONS
// ============================================================

window.initCesium3D = initCesium3D;
window.updateCesiumViewCone = updateCesiumViewCone;
window.updateCesiumActiveMarker = updateCesiumActiveMarker;
window.addCesiumHotspotConnections = addCesiumHotspotConnections;
window.flyToCesiumPanorama = flyToCesiumPanorama;
window.fitCesiumToAllData = fitCesiumToAllData;
window.toggleCesiumTerrain = toggleCesiumTerrain;
window.toggleGoogle3DTiles = toggleGoogle3DTiles;
window.tryLoadGoogle3DTiles = tryLoadGoogle3DTiles;
window.setCesiumView = setCesiumView;
window.setCesiumToken = setCesiumToken;
window.setupCesiumPannellumSync = setupCesiumPannellumSync;