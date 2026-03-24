
import os
import cv2
import numpy as np
import threading
import queue
from tkinter import filedialog, Tk, Label, Button, ttk, LEFT, Frame, NORMAL, DISABLED, Scrollbar, VERTICAL, Y, BOTH, END
from PIL import Image, ImageTk, PngImagePlugin
from ultralytics import YOLO

# Variables globales
input_folder = None
output_folder = None
images_list = []

# Charger le modèle YOLOv8 avec segmentation
model = YOLO("yolo11n-seg.pt")

# File d'attente pour la communication entre le thread de travail et l'interface
update_queue = queue.Queue()

# Créer fenêtre principale
root = Tk()
root.title("Floutage de personnes dans les images (préserve EXIF)")
root.state('zoomed')  # plein écran

# --- Widgets ---

# Frame pour les contrôles du haut
top_frame = Frame(root)
top_frame.pack(pady=10)

# Frame pour les boutons de sélection de dossier
folder_buttons_frame = Frame(top_frame)
folder_buttons_frame.pack()

btn_input = Button(folder_buttons_frame, text="1. Choisir dossier d'images", command=lambda: select_folder('input'))
btn_input.pack(side=LEFT, padx=5)

btn_output = Button(folder_buttons_frame, text="2. Choisir dossier de sortie", command=lambda: select_folder('output'))
btn_output.pack(side=LEFT, padx=5)

btn_process = Button(top_frame, text="3. Lancer le floutage", command=lambda: apply_blur())
btn_process.pack(pady=10)

# Barre de progression et statut
status_label = Label(top_frame, text="En attente...")
status_label.pack()
progress = ttk.Progressbar(top_frame, orient='horizontal', length=600, mode='determinate')
progress.pack()

# --- Zone de journalisation (listing des images) ---
log_frame = Frame(root)
log_frame.pack(pady=10, padx=20, fill=BOTH, expand=True)

# Créer le Treeview pour un affichage en colonnes
log_tree = ttk.Treeview(log_frame, columns=("num", "file", "detections"), show='headings')

# Définir les en-têtes
log_tree.heading("num", text="#")
log_tree.heading("file", text="Fichier traité")
log_tree.heading("detections", text="Personnes détectées")

# Définir la largeur des colonnes
log_tree.column("num", width=50, anchor='center')
log_tree.column("file", width=400)
log_tree.column("detections", width=150, anchor='center')

# Ajouter une barre de défilement
scrollbar = Scrollbar(log_frame, orient=VERTICAL, command=log_tree.yview)
log_tree.configure(yscrollcommand=scrollbar.set)
scrollbar.pack(side='right', fill=Y)
log_tree.pack(side='left', fill=BOTH, expand=True)

# --- Fonctions utilitaires pour la gestion des métadonnées ---

def _read_exif_and_profiles(src_path):
    """Retourne (exif_bytes, icc_profile_bytes, png_text_info) si disponibles, sinon None."""
    exif_bytes = None
    icc_profile = None
    png_text = None
    try:
        with Image.open(src_path) as im:
            exif_bytes = im.info.get("exif", None)
            icc_profile = im.info.get("icc_profile", None)
            # Pour PNG : on tente de récupérer les textes (pas d'EXIF standard)
            if im.format == "PNG":
                png_text = {}
                for k, v in im.info.items():
                    # Conserver uniquement les champs textes pour pnginfo
                    if isinstance(v, (str, int, float)):
                        png_text[k] = str(v)
    except Exception:
        pass
    return exif_bytes, icc_profile, png_text

def _save_with_metadata(output_path, np_bgr_img, src_path):
    """Enregistre np_bgr_img en préservant EXIF/ICC (JPEG) et textes (PNG) du fichier source."""
    # Conversion OpenCV BGR -> PIL RGB
    pil_img = Image.fromarray(cv2.cvtColor(np_bgr_img, cv2.COLOR_BGR2RGB))

    ext = os.path.splitext(output_path)[1].lower()
    exif_bytes, icc_profile, png_text = _read_exif_and_profiles(src_path)

    if ext in (".jpg", ".jpeg"):
        save_kwargs = {"format": "JPEG", "quality": 95}
        if exif_bytes:
            save_kwargs["exif"] = exif_bytes
        if icc_profile:
            save_kwargs["icc_profile"] = icc_profile
        pil_img.save(output_path, **save_kwargs)
    elif ext == ".png":
        # PNG : pas d'EXIF, mais on peut conserver d'éventuels textes/ICC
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
        pil_img.save(output_path, **save_kwargs)
    else:
        # Autres formats : tenter un enregistrement raisonnable (sans promesse de métadonnées)
        pil_img.save(output_path)


def select_folder(folder_type):
    global input_folder, output_folder, images_list
    label = "d'images" if folder_type == 'input' else 'de sortie'
    directory = filedialog.askdirectory(title=f"Choisir le dossier {label}")
    if not directory:
        return

    if folder_type == 'input':
        input_folder = directory
        images_list = [f for f in os.listdir(input_folder) if f.lower().endswith(('.jpg', '.jpeg', '.png'))]
        status_label.config(text=f"{len(images_list)} image(s) trouvée(s). Prêt à choisir le dossier de sortie.")
    else:
        output_folder = directory
        status_label.config(text=f"Dossier de sortie : {output_folder}. Prêt à lancer le traitement.")

def blur_worker():

    """Fonction de traitement exécutée dans un thread séparé pour ne pas geler l'interface."""
    try:
        total = len(images_list)
        update_queue.put(('progress_max', total))

        for i, filename in enumerate(images_list):
            src_path = os.path.join(input_folder, filename)
            image = cv2.imread(src_path)
            if image is None:
                continue

            blurred = image.copy()
            results = model(image, imgsz=(1024, 2048))[0]
            people_count = 0

            if results.masks is not None:
                for cls, mask in zip(results.boxes.cls, results.masks.xy):
                    # Filtrer pour ne garder que les personnes (classe 0)
                    if int(cls) != 0:
                        continue
                    people_count += 1

                    binary_mask = np.zeros(image.shape[:2], dtype=np.uint8)
                    contour = mask.astype(np.int32).reshape(-1, 1, 2)
                    cv2.drawContours(binary_mask, [contour], -1, 255, thickness=cv2.FILLED)
                    temp_blur = cv2.GaussianBlur(blurred, (99, 99), 0)
                    blurred[binary_mask == 255] = temp_blur[binary_mask == 255]

            # --- Ajout du flou à rayures verticales en bas de l'image ---
            img_h, img_w = blurred.shape[:2]
            band_height = 1000
            # S'assurer que la bande ne dépasse pas la hauteur de l'image
            roi_y_start = max(0, img_h - band_height)
            bottom_band_roi = blurred[roi_y_start:img_h, 0:img_w]

            if bottom_band_roi.size > 0:
                # Réduire la ROI à une hauteur de 1 pixel pour moyenner chaque colonne.
                # cv2.INTER_AREA est efficace pour la réduction car il moyenne les pixels.
                temp_strip = cv2.resize(bottom_band_roi, (bottom_band_roi.shape[1], 1), interpolation=cv2.INTER_AREA)

                # Étirer cette ligne de pixels sur toute la hauteur de la ROI pour créer les bandes.
                # cv2.INTER_NEAREST est rapide et crée des bandes verticales nettes.
                vertical_stripes_blur = cv2.resize(temp_strip, (bottom_band_roi.shape[1], bottom_band_roi.shape[0]), interpolation=cv2.INTER_NEAREST)

                # Replacer la zone floutée dans l'image principale.
                blurred[roi_y_start:img_h, 0:img_w] = vertical_stripes_blur

            # Enregistrement en préservant les EXIF/métadonnées quand c'est possible
            output_path = os.path.join(output_folder, filename)
            _save_with_metadata(output_path, blurred, src_path)

            # Envoyer les mises à jour à l'interface via la queue
            update_queue.put(('log', (i + 1, filename, people_count)))
            update_queue.put(('progress', i + 1))
            update_queue.put(('status', f"Traitement {i+1}/{total} : {filename}"))

        update_queue.put(('done', None))
    except Exception as e:
        update_queue.put(('error', str(e)))

def check_queue():
    """Vérifie la queue pour les mises à jour de l'interface et les applique."""
    try:
        while not update_queue.empty():
            msg_type, data = update_queue.get_nowait()
            if msg_type == 'progress_max':
                progress["maximum"] = data
            elif msg_type == 'log':
                log_tree.insert("", END, values=data)
                log_tree.yview_moveto(1)
            elif msg_type == 'progress':
                progress["value"] = data
            elif msg_type == 'status':
                status_label.config(text=data)
            elif msg_type == 'done' or msg_type == 'error':
                final_message = "Traitement terminé !" if msg_type == 'done' else f"Erreur: {data}"
                status_label.config(text=final_message)
                btn_input.config(state=NORMAL)
                btn_output.config(state=NORMAL)
                btn_process.config(state=NORMAL)
                return  # Arrêter la vérification
    finally:
        root.after(100, check_queue)  # Continue de vérifier toutes les 100ms

def apply_blur():
    if not input_folder or not output_folder or not images_list:
        status_label.config(text="Merci de choisir les dossiers d'entrée et de sortie avant de commencer.")
        return

    # Vider le journal des traitements précédents
    for item in log_tree.get_children():
        log_tree.delete(item)

    # Désactiver les boutons pendant le traitement
    btn_input.config(state=DISABLED)
    btn_output.config(state=DISABLED)
    btn_process.config(state=DISABLED)  # Désactiver le bouton de traitement

    # Lancer le traitement dans un thread séparé
    thread = threading.Thread(target=blur_worker, daemon=True)
    thread.start()

    # Commencer à vérifier la queue pour les mises à jour de l'interface
    root.after(100, check_queue)

# Lancer l'appli
root.mainloop()
