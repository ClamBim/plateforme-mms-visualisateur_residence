// ============================================================
// data_ingestion.js — Universal Data Loader
// Auteure : IGT AMAL EL FADILI — CLAM BIM
// ============================================================
//
// Module d'ingestion multi-format pour la Plateforme MMS.
// Remplace la logique d'import basique d'upload.js par un
// chargeur universel capable de traiter simultanément :
//
//   ① CSV / Excel  → trajectoires GPS (multi-fichiers supporté)
//   ② JSON         → métadonnées, data.json DVV existant
//   ③ TXT PointCab → plans d'étages géoréférencés (envoyés au serveur Flask)
//   ④ Images 360°  → panoramas (inchangé vs upload.js)
//
// Pipeline principal :
//
//   [Fichiers déposés]
//        │
//        ▼ detectFileType()
//        │
//        ├──► CSV/Excel      ──► parseCSVFiles()
//        ├──► JSON            ──► parseJSONFile()              → processJSONData()
//        ├──► TXT PointCab    ──► _onFloorPlanFilesSelected()  ─┐
//        │                                                        │
//        └──► (mergeDataSources)  ◄───────────────────────────────┘
//                    │
//                    ▼
//             callGenerateDVV()  ──► POST /generate-dvv (serveur Flask)
//                    │
//                    ▼
//             platformData (format DVV { scenes, floors, settings })
//
// ============================================================

'use strict';

// ── Configuration ─────────────────────────────────────────────────────────────
const DVV_SERVER_URL     = 'http://localhost:5000';
const DVV_TIMEOUT_MS     = 120_000;    // 2 min max pour la génération DVV
const DVV_ENDPOINT       = `${DVV_SERVER_URL}/generate-dvv`;
const DVV_HEALTH_TIMEOUT = 3_000;

// ── État de l'ingestion ───────────────────────────────────────────────────────
const ingestionState = {
    csvFiles         : [],    // File[] — fichiers CSV/Excel chargés
    jsonFile         : null,  // File  — fichier JSON DVV ou MMS classique
    floorPlanTxtFiles: [],    // File[] — fichiers TXT PointCab (coordonnées, un par étage)
    floorPlanPngFiles: [],    // File[] — fichiers PNG PointCab (images des plans, optionnel)
    imageFiles       : [],    // File[] — panoramas 360°
    pointcloud       : null,  // File  — nuage de points

    // Paramètres de navigation (valeurs fixes, non exposées dans l'UI)
    floorAlts   : [],
    maxDistance : 5.0,
    crossFloor  : 8.0,
    minHotspots : 2,
    maxHotspots : 4,
    buildingName: '',
};

// ── Événements DOM ─────────────────────────────────────────────────────────────
// Ces handlers sont attachés après le chargement du DOM (initDataIngestion)

/**
 * Initialise le module d'ingestion.
 * Appelé une fois depuis index.html (DOMContentLoaded).
 */
function initDataIngestion() {
    _bindFileInput('csv-upload',          _onMainFileSelected);   // JSON / CSV / Excel
    _bindFileInput('floorplan-upload',    _onFloorPlanFilesSelected);
    _bindFileInput('images-upload',       _onImagesSelected);
    _bindFileInput('pointcloud-upload',   _onPointcloudSelected);

    // ── Champ altitudes d'étage (optionnel — algo DVV) ─────────────────────
    const floorAltsInput = document.getElementById('floor-alts-input');
    const floorAltsClear = document.getElementById('floor-alts-clear-btn');
    const floorAltsStatus = document.getElementById('floor-alts-status');

    if (floorAltsInput) {
        floorAltsInput.addEventListener('input', () => {
            const raw = floorAltsInput.value.trim();
            if (!raw) {
                ingestionState.floorAlts = [];
                window._dvvUserFloorAlts = [];
                if (floorAltsStatus) floorAltsStatus.textContent = '';
                return;
            }
            const alts = raw.split(/[,;\s]+/)
                .map(v => parseFloat(v.trim()))
                .filter(v => !isNaN(v))
                .sort((a, b) => a - b);
            ingestionState.floorAlts    = alts;
            window._dvvUserFloorAlts    = alts;
            window._dvvDistanceMax      = ingestionState.maxDistance;
            window._dvvMinHotspots      = ingestionState.minHotspots;
            window._dvvMaxHotspots      = ingestionState.maxHotspots;
            if (floorAltsStatus) {
                if (alts.length >= 2) {
                    const labels = alts.map((a, i) => 'N' + i + ': ' + a + 'm');
                    floorAltsStatus.textContent = '✅ ' + alts.length + ' niveaux : ' + labels.join(' | ');
                    floorAltsStatus.style.color = '#4caf50';
                } else if (alts.length === 1) {
                    floorAltsStatus.textContent = '⚠️ Entrez au moins 2 altitudes pour activer la séparation par étage';
                    floorAltsStatus.style.color = '#ff9800';
                } else {
                    floorAltsStatus.textContent = '❌ Format invalide — utilisez des nombres séparés par des virgules';
                    floorAltsStatus.style.color = '#f44336';
                }
            }
        });
    }
    if (floorAltsClear) {
        floorAltsClear.addEventListener('click', () => {
            if (floorAltsInput) floorAltsInput.value = '';
            ingestionState.floorAlts = [];
            window._dvvUserFloorAlts = [];
            if (floorAltsStatus) floorAltsStatus.textContent = '';
        });
    }

    // Bouton de génération — clic manuel annule le compte à rebours et génère
    const genBtn = document.getElementById('generate-btn');
    if (genBtn) {
        genBtn.addEventListener('click', () => {
            // Annuler le timer auto si en cours
            if (_autoGenTimer) {
                clearTimeout(_autoGenTimer);
                _autoGenTimer = null;
            }
            genBtn.classList.remove('generate-btn--countdown');
            genBtn.textContent = _BTN_LABEL_DEFAULT;
            generatePlatformDVV();
        });
    }

    // Vérification disponibilité du serveur
    checkDVVServer().then(ok => {
        _setServerStatus(ok);
    });
}

function _bindFileInput(id, handler) {
    const el = document.getElementById(id);
    if (el) el.addEventListener('change', e => handler(e.target.files));
}

function _bindInput(id, handler) {
    const el = document.getElementById(id);
    if (el) el.addEventListener('input', e => handler(e.target.value));
}

// ══════════════════════════════════════════════════════════════════════════════
// SECTION A — HANDLERS DE FICHIERS
// ══════════════════════════════════════════════════════════════════════════════

/**
 * Handler principal de l'input #csv-upload (section 1).
 * Route automatiquement vers le bon handler selon l'extension.
 */
function _onMainFileSelected(files) {
    const file = files[0];
    if (!file) return;
    const ext = file.name.split('.').pop().toLowerCase();
    if (ext === 'json') {
        _onJSONFileSelected(files);
    } else if (['csv', 'xlsx', 'xls'].includes(ext)) {
        _onCSVFilesSelected(files);
    }
}

/**
 * Fichiers CSV / Excel — trajectoires GPS
 */
function _onCSVFilesSelected(files) {
    const list = Array.from(files).filter(f =>
        /\.(csv|xlsx|xls)$/i.test(f.name)
    );
    if (!list.length) return;

    ingestionState.csvFiles = list;
    const names = list.map(f => f.name).join(', ');
    _setStatus('csv-status', `✅ ${list.length} fichier(s) CSV chargé(s) : ${names}`, 'success');
    _checkReadyToGenerate();
}

/**
 * Fichier JSON — format DVV ou MMS classique
 */
function _onJSONFileSelected(files) {
    const file = files[0];
    if (!file) return;

    ingestionState.jsonFile = file;
    ingestionState.csvFiles = [];   // JSON prime sur CSV

    // Lire et détecter le format
    const reader = new FileReader();
    reader.onload = (e) => {
        try {
            const parsed = JSON.parse(e.target.result);
            const format = Array.isArray(parsed.scenes)    ? 'DVV (scenes/linkHotspots)'
                         : Array.isArray(parsed.panoramas) ? 'MMS classique (panoramas/hotspots)'
                         : 'Format inconnu';
            const count  = (parsed.scenes || parsed.panoramas || []).length;
            _setStatus('csv-status',
                `✅ JSON ${format} — ${count} panoramas`, 'success');
        } catch {
            _setStatus('csv-status', '❌ Fichier JSON invalide', 'error');
            ingestionState.jsonFile = null;
        }
    };
    reader.readAsText(file, 'UTF-8');
    _checkReadyToGenerate();
}

/**
 * Fichiers PointCab — plans d'étages (PNG + TXT)
 * Les .txt portent les coordonnées géoréférencées (un par étage, dans l'ordre N0, N1, …)
 * Les .png sont les images des plans (optionnels).
 */
function _onFloorPlanFilesSelected(files) {
    const all  = Array.from(files);
    const txts = all.filter(f => /\.txt$/i.test(f.name));
    const pngs = all.filter(f => /\.png$/i.test(f.name));

    if (!txts.length && !pngs.length) return;

    ingestionState.floorPlanTxtFiles = txts;
    ingestionState.floorPlanPngFiles = pngs;

    // Construire le résumé d'affichage
    const txtNames = txts.map((f, i) => `Étage ${i}: ${f.name}`).join(' | ');
    const pngNames = pngs.map(f => f.name).join(', ');

    let msg = '';
    if (txts.length) {
        msg += `✅ ${txts.length} plan(s) TXT PointCab : ${txtNames}`;
        if (pngs.length) msg += ` + ${pngs.length} PNG`;
    } else if (pngs.length) {
        msg = `⚠️ ${pngs.length} PNG chargés — ajoutez les fichiers .txt pour le géoréférencement : ${pngNames}`;
    }

    _setStatus('floorplan-status', msg, txts.length ? 'success' : 'warning');
    _checkReadyToGenerate();
}

/**
 * Images 360° — panoramas
 */
function _onImagesSelected(files) {
    const list = Array.from(files);
    if (!list.length) return;

    ingestionState.imageFiles = list;

    // Reconstruire l'imageIndex (compatible avec upload.js)
    if (typeof buildImageIndex === 'function') buildImageIndex(list);

    _setStatus('images-status', `✅ ${list.length} images panoramiques chargées`, 'success');
    _checkReadyToGenerate();
}

/**
 * Nuage de points — optionnel
 */
function _onPointcloudSelected(files) {
    const file = files[0];
    if (!file) return;
    ingestionState.pointcloud = file;
    _setStatus('pointcloud-status',
        `✅ ${file.name} (${(file.size/1024/1024).toFixed(2)} MB)`, 'success');
}

// ══════════════════════════════════════════════════════════════════════════════
// SECTION B — DÉTECTION DE TYPE DE FICHIER
// ══════════════════════════════════════════════════════════════════════════════

/**
 * Détecte le type d'un fichier depuis son extension.
 * @returns {'csv'|'excel'|'json'|'floorplan_txt'|'floorplan_png'|'image'|'pointcloud'|'unknown'}
 */
function detectFileType(file) {
    const ext  = file.name.split('.').pop().toLowerCase();
    const name = file.name.toLowerCase();
    if (['csv'].includes(ext))                        return 'csv';
    if (['xlsx', 'xls'].includes(ext))                return 'excel';
    if (ext === 'json')                               return 'json';
    if (ext === 'txt')                                return 'floorplan_txt';
    // PNG : distinguer plan d'étage (si nom contient S1/RDC/R1/R2/etage/floor/plan)
    // vs panorama normal. Par défaut, les PNG sélectionnés dans la section floorplan
    // sont traités comme plans. Ici on les classe en 'image' pour la drop-zone globale.
    if (['jpg','jpeg','png','webp'].includes(ext))    return 'image';
    if (['ply','xyz','pts','las','e57'].includes(ext)) return 'pointcloud';
    return 'unknown';
}

/**
 * Distribue automatiquement les fichiers déposés (drag & drop multi-fichiers)
 * vers les bons slots de l'état d'ingestion.
 *
 * @param {File[]} files — liste de fichiers déposés simultanément
 */
function autoDistributeFiles(files) {
    const groups = {
        csv: [], excel: [], json: [],
        floorplan_txt: [], floorplan_png: [],
        image: [], pointcloud: []
    };

    for (const file of files) {
        const type = detectFileType(file);
        if (type !== 'unknown') {
            if (groups[type] !== undefined) groups[type].push(file);
        }
    }

    if (groups.csv.length || groups.excel.length) {
        _onCSVFilesSelected([...groups.csv, ...groups.excel]);
    }
    if (groups.json.length) {
        _onJSONFileSelected(groups.json);
    }
    if (groups.floorplan_txt.length || groups.floorplan_png.length) {
        _onFloorPlanFilesSelected([...groups.floorplan_txt, ...groups.floorplan_png]);
    }
    if (groups.image.length) {
        _onImagesSelected(groups.image);
    }
    if (groups.pointcloud.length) {
        _onPointcloudSelected(groups.pointcloud);
    }

    _showAutoDistributionReport(groups);
}

function _showAutoDistributionReport(groups) {
    const lines = [];
    if (groups.csv.length)           lines.push(`📊 ${groups.csv.length} CSV`);
    if (groups.excel.length)         lines.push(`📊 ${groups.excel.length} Excel`);
    if (groups.json.length)          lines.push(`📋 ${groups.json.length} JSON`);
    if (groups.floorplan_txt.length) lines.push(`🗺️ ${groups.floorplan_txt.length} TXT plans`);
    if (groups.image.length) lines.push(`🖼️ ${groups.image.length} images`);
    if (groups.pointcloud.length) lines.push(`☁️ ${groups.pointcloud.length} nuage`);
    if (lines.length) {
        console.log('🗂️ Auto-distribution des fichiers :', lines.join(' | '));
    }
}

// ══════════════════════════════════════════════════════════════════════════════
// SECTION C — COMMUNICATION SERVEUR
// ══════════════════════════════════════════════════════════════════════════════

/**
 * Vérifie si le serveur Flask est disponible (endpoint /health).
 * @returns {Promise<boolean>}
 */
async function checkDVVServer() {
    try {
        const ctrl  = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), DVV_HEALTH_TIMEOUT);
        const res   = await fetch(`${DVV_SERVER_URL}/health`, { signal: ctrl.signal });
        clearTimeout(timer);
        return res.ok;
    } catch {
        return false;
    }
}

/**
 * Envoie les fichiers CSV + plans PointCab au serveur /generate-dvv.
 * Le serveur appelle DVV_multicsv.run_dvv_pipeline() et retourne le data.json DVV.
 *
 * @param {File[]}  csvFiles         — fichiers CSV de trajectoire
 * @param {File[]}  floorPlanTxtFiles — fichiers TXT PointCab (un par étage)
 * @param {Object}  params            — paramètres de génération
 * @param {function} onProgress       — callback(message)
 * @returns {Promise<Object>}          — data.json DVV { scenes, floors, settings }
 */
async function callGenerateDVV(csvFiles, floorPlanTxtFiles, params, onProgress) {
    onProgress('🗺️ Envoi des données au serveur DVV...');

    const form = new FormData();

    // ── CSV de trajectoires ─────────────────────────────────────────────────
    for (const file of csvFiles) {
        form.append('csv_files[]', file, file.name);
    }

    // ── Plans PointCab par étage (fichiers TXT) ─────────────────────────────
    for (let i = 0; i < floorPlanTxtFiles.length; i++) {
        form.append(`txt_floor_${i}`, floorPlanTxtFiles[i], floorPlanTxtFiles[i].name);
    }

    // ── Paramètres ──────────────────────────────────────────────────────────
    form.append('floor_altitudes',  JSON.stringify(params.floorAlts   || []));
    form.append('max_distance',     String(params.maxDistance          || 5.0));
    form.append('cross_floor_dist', String(params.crossFloor           || 8.0));
    form.append('min_hotspots',     String(params.minHotspots          || 2));
    form.append('max_hotspots',     String(params.maxHotspots          || 4));
    form.append('building_name',    params.buildingName                || '');
    form.append('csv_format',       'auto');
    form.append('output_format',    'dvv');     // → server retourne le schéma DVV

    const ctrl  = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), DVV_TIMEOUT_MS);

    try {
        onProgress('⚙️ Analyse altimétrique + génération des hotspots...');
        const res = await fetch(DVV_ENDPOINT, {
            method: 'POST',
            body  : form,
            signal: ctrl.signal,
        });
        clearTimeout(timer);

        if (!res.ok) {
            const err = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
            throw new Error(err.error || `HTTP ${res.status}`);
        }

        const data = await res.json();
        onProgress('✅ Données DVV reçues du serveur');
        return data;

    } catch (err) {
        clearTimeout(timer);
        if (err.name === 'AbortError') {
            throw new Error('Timeout — le serveur a mis trop de temps à répondre');
        }
        throw err;
    }
}

// ══════════════════════════════════════════════════════════════════════════════
// SECTION D — POINT D'ENTRÉE PRINCIPAL : generatePlatformDVV()
// ══════════════════════════════════════════════════════════════════════════════

/**
 * Orchestre la génération complète de la plateforme depuis les fichiers chargés.
 *
 * Pipeline :
 *   1. Valider les données disponibles
 *   2. Si JSON DVV → processJSONData() directement
 *   3. Si CSV(s) → appel serveur /generate-dvv (+ plans PointCab si fournis)
 *      ou fallback local si serveur absent
 *   4. Filtrer par images disponibles
 *   5. Construire les URLs blob
 *   6. Charger le nuage de points (optionnel)
 *   7. Lancer l'application principale
 */
async function generatePlatformDVV() {
    const st = ingestionState;

    // ── Validation ────────────────────────────────────────────────────────────
    const hasData   = st.csvFiles.length > 0 || st.jsonFile !== null;
    const hasImages = st.imageFiles.length > 0;

    if (!hasData) {
        alert('⚠️ Veuillez charger au moins un fichier CSV ou JSON de trajectoire.');
        return;
    }
    if (!hasImages) {
        alert('⚠️ Veuillez charger les images panoramiques.');
        return;
    }

    if (typeof showLoading === 'function') showLoading('🚀 Génération DVV...');

    try {
        let platformData;

        // ── Branche A : JSON DVV ou MMS classique déjà disponible ─────────────
        if (st.jsonFile && !st.csvFiles.length) {
            if (typeof showLoading === 'function')
                showLoading('📋 Lecture du fichier JSON...');

            const jsonRaw = await _readJSONFileDVV(st.jsonFile);
            platformData  = _normalizeToPlatformFormat(jsonRaw);

        } else {
            // ── Branche B : CSV(s) → serveur DVV (avec plans PointCab optionnels) ─
            const serverOk = await checkDVVServer();

            if (serverOk) {
                // Appel serveur DVV
                const dvvResult = await callGenerateDVV(
                    st.csvFiles,
                    st.floorPlanTxtFiles,
                    {
                        floorAlts   : st.floorAlts,
                        maxDistance : st.maxDistance,
                        crossFloor  : st.crossFloor,
                        minHotspots : st.minHotspots,
                        maxHotspots : st.maxHotspots,
                        buildingName: st.buildingName,
                    },
                    msg => { if (typeof showLoading === 'function') showLoading(msg); }
                );
                platformData = _normalizeToPlatformFormat(dvvResult);

            } else {
                // Fallback local : utiliser les fonctions existantes d'upload.js
                console.warn('⚠️ Serveur DVV indisponible — fallback local upload.js');
                if (typeof showLoading === 'function')
                    showLoading('⚠️ Serveur hors ligne — traitement local...');

                // Lire chaque CSV et les fusionner
                const allRows = await _readAllCSVsLocally(st.csvFiles);

                // Compatibilité upload.js : processCSVData() + filterByAvailableImages()
                if (typeof processCSVData === 'function') {
                    platformData = processCSVData(allRows);
                } else {
                    throw new Error('processCSVData() non disponible — vérifiez upload.js');
                }
            }
        }

        // ── Étape 2 : Filtrage par images disponibles ─────────────────────────
        if (typeof showLoading === 'function')
            showLoading('🔍 Correspondance données ↔ images...');

        if (typeof filterByAvailableImages === 'function') {
            const filtered = filterByAvailableImages(platformData);
            platformData   = filtered;
        }

        if (!platformData.panoramas || platformData.panoramas.length === 0) {
            throw new Error(
                'Aucun panorama ne correspond aux images chargées.\n' +
                'Vérifiez que les noms de fichiers CSV correspondent aux noms des images.'
            );
        }

        // ── Étape 3 : Détection locale des étages (fallback) ──────────────────
        const _dvvAlts3 = (st.floorAlts || []).filter(a => !isNaN(parseFloat(a)));
        if (typeof _applyLocalFloorFallback === 'function') {
            _applyLocalFloorFallback(platformData.panoramas, _dvvAlts3);
        }

        // ── Étape 3b : Génération locale des hotspots (algo DVV fallback) ──────
        // Déclenché si le serveur n'a pas généré de hotspots (branche CSV offline
        // ou JSON source sans hotspots pré-calculés).
        const _dvvTotalHs3 = platformData.panoramas.reduce((s, p) => s + (p.hotspots?.length || 0), 0);
        if (_dvvTotalHs3 === 0 && typeof _generateHotspotsLocal === 'function') {
            console.log('🔗 Hotspots manquants — génération locale (algo DVV)...');
            _generateHotspotsLocal(platformData.panoramas, {
                distanceMax: st.maxDistance  || 5.0,
                minHotspots: st.minHotspots  || 2,
                maxHotspots: st.maxHotspots  || 4,
            });
        }

        // ── Étape 4 : Construction des URLs blob ──────────────────────────────
        if (typeof showLoading === 'function')
            showLoading('🖼️ Préparation des images...');

        const imageUrls = _buildImageUrls(st.imageFiles);

        // ── Étape 5 : Nuage de points (optionnel) ─────────────────────────────
        if (st.pointcloud) {
            if (typeof showLoading === 'function')
                showLoading('☁️ Chargement du nuage de points...');
            window.appPointcloudUrl  = URL.createObjectURL(st.pointcloud);
            window.appPointcloudName = st.pointcloud.name;
            if (typeof parsePointCloudFile === 'function') {
                try {
                    window.appPointcloudData = await parsePointCloudFile(st.pointcloud);
                } catch (err) {
                    console.warn('Nuage de points ignoré :', err.message);
                }
            }
        }

        // ── Étape 6 : Lancement de la plateforme ─────────────────────────────
        window.appPlatformData = platformData;
        window.appImageUrls    = imageUrls;

        document.getElementById('upload-screen').style.display = 'none';
        document.getElementById('main-app').style.display      = 'flex';

        setTimeout(() => {
            if (typeof initializeApp === 'function') {
                initializeApp(platformData, imageUrls);
            }
            if (typeof buildFloorSelector === 'function') {
                setTimeout(buildFloorSelector, 150);
            }
            if (typeof hideLoading === 'function') hideLoading();
        }, 500);

    } catch (error) {
        if (typeof hideLoading === 'function') hideLoading();
        alert('❌ Erreur lors de la génération :\n' + error.message);
        console.error('[DVV] generatePlatformDVV :', error);
    }
}

// ══════════════════════════════════════════════════════════════════════════════
// SECTION E — UTILITAIRES INTERNES
// ══════════════════════════════════════════════════════════════════════════════

/**
 * Lit un fichier JSON (DVV ou classique) et valide sa structure.
 * @returns {Promise<Object>}
 */
async function _readJSONFileDVV(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = (e) => {
            try {
                const parsed = JSON.parse(e.target.result);
                const hasDVV = Array.isArray(parsed.scenes)    && parsed.scenes.length    > 0;
                const hasOld = Array.isArray(parsed.panoramas) && parsed.panoramas.length > 0;
                if (!hasDVV && !hasOld) {
                    reject(new Error(
                        'JSON invalide : "scenes" ou "panoramas" manquant.\n' +
                        'Formats supportés :\n' +
                        '  • DVV  : { "scenes": [...] }\n' +
                        '  • MMS  : { "panoramas": [...] }'
                    ));
                    return;
                }
                resolve(parsed);
            } catch (err) {
                reject(new Error('Parsing JSON échoué : ' + err.message));
            }
        };
        reader.onerror = () => reject(new Error('Lecture du fichier JSON échouée'));
        reader.readAsText(file, 'UTF-8');
    });
}

/**
 * Convertit n'importe quelle source de données (DVV scenes ou classique panoramas)
 * vers le format interne plat { panoramas: [...] } attendu par l'application.
 *
 * Délègue à processJSONData() si disponible (upload.js),
 * sinon implémente une conversion minimale.
 *
 * @param {Object} raw — objet parsé (DVV ou classique)
 * @returns {{ panoramas: Array }}
 */
function _normalizeToPlatformFormat(raw) {
    // Si processJSONData() est disponible depuis upload.js → l'utiliser
    // (supporte déjà les deux formats depuis notre mise à jour précédente)
    if (typeof processJSONData === 'function') {
        return processJSONData(raw);
    }

    // Fallback minimal : conversion directe
    const sourceList = raw.scenes || raw.panoramas || [];
    const isDVV      = Array.isArray(raw.scenes);

    return {
        panoramas: sourceList.map(item => {
            const pos      = item.position || {};
            const lat      = isDVV ? pos.lat : (item.lat || 0);
            const lon      = isDVV ? (pos.lng || pos.lon) : (item.lng || item.lon || 0);
            const alt      = isDVV ? (pos.alt || 0) : (item.altitude_csv || item.altitude || 0);
            const hotspots = isDVV ? (item.linkHotspots || []) : (item.hotspots || []);

            return {
                filename    : item.id || item.image || '',
                lat, lon,
                x           : item.x || 0,
                y           : item.y || 0,
                z           : alt,
                altitude_csv: alt,
                altitude    : alt,
                floor       : isDVV ? (item.floor || 0) : (item.z || 0),
                heading     : 0,
                hotspots,
            };
        }).filter(p => p.filename),
    };
}

/**
 * Lit plusieurs fichiers CSV localement et fusionne les lignes.
 * Utilise readExcelCSV() de upload.js si disponible.
 *
 * @param {File[]} files
 * @returns {Promise<Array<Object>>}
 */
async function _readAllCSVsLocally(files) {
    if (typeof readExcelCSV !== 'function') {
        throw new Error('readExcelCSV() non disponible — vérifiez upload.js');
    }

    const allRows = [];
    const seen    = new Set();

    for (const file of files) {
        try {
            const rows = await readExcelCSV(file);
            for (const row of rows) {
                const key = row.file_name || row.filename || row.ImageName || '';
                if (key && !seen.has(key)) {
                    seen.add(key);
                    allRows.push(row);
                }
            }
        } catch (err) {
            console.warn(`CSV '${file.name}' ignoré :`, err.message);
        }
    }

    console.log(`📊 Fusion de ${files.length} CSV : ${allRows.length} lignes uniques`);
    return allRows;
}

/**
 * Construit la Map<clé, File> pour le chargement lazy des images.
 * Aucun blob URL n'est créé ici : ils sont générés à la demande par
 * resolveImageUrl() dans app.js (LRU cache de 10 URLs max simultanés).
 *
 * 4 clés par image (exact, sans extension, minuscules, normalisé) pour
 * absorber les variations de nommage entre CSV et fichiers réels.
 *
 * Expose window.appImageFileMap pour que app.js puisse y accéder.
 *
 * @param {File[]} imageFiles
 * @returns {Object} — objet vide (rétrocompatibilité initializeApp)
 */
function _buildImageUrls(imageFiles) {
    const fileMap = new Map();
    for (const file of imageFiles) {
        const name  = file.name;
        const noExt = name.replace(/\.(jpg|jpeg|png|gif|webp)$/i, '');
        const norm  = noExt.toLowerCase().trim();
        fileMap.set(name,               file);   // exact
        fileMap.set(noExt,              file);   // sans extension
        fileMap.set(name.toLowerCase(), file);   // minuscules
        fileMap.set(norm,               file);   // normalisé
    }
    window.appImageFileMap = fileMap;   // consommé par resolveImageUrl() dans app.js
    return {};   // rétrocompatibilité : initializeApp() reçoit un objet vide
}

// ══════════════════════════════════════════════════════════════════════════════
// SECTION F — UI HELPERS
// ══════════════════════════════════════════════════════════════════════════════

function _setStatus(elementId, message, type = 'info') {
    const el = document.getElementById(elementId);
    if (!el) return;
    el.textContent = message;
    el.className   = `status ${type === 'success' ? 'success' :
                               type === 'error'   ? 'error'   :
                               type === 'warning' ? 'warning' : ''}`;
}

function _setServerStatus(online) {
    const el = document.getElementById('dvv-server-status');
    if (!el) return;
    el.textContent = online
        ? '🟢 Serveur DVV connecté — génération avancée disponible'
        : '🔴 Serveur DVV hors ligne — mode local (sans plans d\'étages)';
    el.className = online ? 'server-status online' : 'server-status offline';
}

// ── Timer d'auto-génération ────────────────────────────────────────────────
let _autoGenTimer = null;          // handle du setTimeout
const _BTN_LABEL_DEFAULT = '⚡ Générer la plateforme';
const _BTN_LABEL_CSV     = ' Générer la plateforme';  // texte HTML original

/**
 * Active/désactive le bouton et déclenche automatiquement la génération
 * dès que CSV (ou JSON) ET images sont disponibles.
 * Un compte à rebours d'1 s est affiché — charger de nouveaux fichiers
 * l'annule et le repart.
 */
function _checkReadyToGenerate() {
    const hasData   = ingestionState.csvFiles.length > 0
                   || ingestionState.jsonFile !== null;
    const hasImages = ingestionState.imageFiles.length > 0;
    const ready     = hasData && hasImages;

    const btn = document.getElementById('generate-btn');

    // ── Annuler tout compte à rebours en cours ──────────────────────────────
    if (_autoGenTimer) {
        clearTimeout(_autoGenTimer);
        _autoGenTimer = null;
        if (btn) {
            btn.textContent = _BTN_LABEL_DEFAULT;
            btn.classList.remove('generate-btn--countdown');
        }
    }

    if (!btn) return;
    btn.disabled = !ready;

    // ── Si pas prêt → rien de plus ─────────────────────────────────────────
    if (!ready) return;

    // ── Ne pas re-lancer si la plateforme est déjà ouverte ─────────────────
    const uploadScreen = document.getElementById('upload-screen');
    if (uploadScreen && uploadScreen.style.display === 'none') return;

    // ── Compte à rebours 3 → 2 → 1 → GO ────────────────────────────────────
    let remaining = 3;
    btn.classList.add('generate-btn--countdown');

    function tick() {
        if (!document.getElementById('generate-btn')) return;   // sécurité DOM
        if (remaining > 0) {
            btn.textContent = `⏳ Génération dans ${remaining}s… (annuler ?)`;
            remaining--;
            _autoGenTimer = setTimeout(tick, 1000);
        } else {
            _autoGenTimer = null;
            btn.classList.remove('generate-btn--countdown');
            btn.textContent = _BTN_LABEL_DEFAULT;
            generatePlatformDVV();
        }
    }
    tick();
}

// ══════════════════════════════════════════════════════════════════════════════
// SECTION G — DRAG & DROP UNIVERSEL
// ══════════════════════════════════════════════════════════════════════════════

/**
 * Active le drag & drop sur une zone HTML.
 * Distribue automatiquement les fichiers déposés selon leur type.
 *
 * @param {string|HTMLElement} target — sélecteur CSS ou élément DOM
 */
function enableDropZone(target) {
    const el = typeof target === 'string'
        ? document.querySelector(target)
        : target;
    if (!el) return;

    el.addEventListener('dragover', e => {
        e.preventDefault();
        el.classList.add('drag-over');
    });

    el.addEventListener('dragleave', () => {
        el.classList.remove('drag-over');
    });

    el.addEventListener('drop', e => {
        e.preventDefault();
        el.classList.remove('drag-over');
        const files = Array.from(e.dataTransfer.files);
        if (files.length) autoDistributeFiles(files);
    });
}

// ── Exposer les fonctions publiques ──────────────────────────────────────────
window.DataIngestion = {
    init            : initDataIngestion,
    detectFileType,
    autoDistribute  : autoDistributeFiles,
    enableDropZone,
    checkServer     : checkDVVServer,
    generatePlatform: generatePlatformDVV,
    getState        : () => ({ ...ingestionState }),
};
