import tkinter as tk
from tkinter import filedialog, messagebox
import os
import pandas as pd
from PIL import Image
import piexif
import fractions
from pyproj import Transformer
from fractions import Fraction
import numpy as np
import shutil

class App(tk.Tk):
    def __init__(self):
        self.script_executed = True
        super().__init__()
        self.title("Interface de Configuration")
        self.geometry("500x350")

        # Champs pour les chemins des fichiers
        self.csv_path_entry = self.create_entry("Chemin du fichier Position :", row=0)
        self.image_path_entry = self.create_entry("Chemin du dossier des images :", row=1)
        self.correction_angle = self.create_entry("Correction de l'angle pour le local :", row=2)
        self.correction_angle.insert(0, "0")

        # Menu pour choisir le type d'appareil
        self.device_var = tk.StringVar()
        self.device_var.set("VLX")  # Type d'appareil par défaut
        self.device_menu = tk.OptionMenu(self, self.device_var, "VLX", "MX50", "MS-96", "X9/X7/TX8")
        self.device_menu.grid(row=3, column=1, padx=10, pady=5, sticky=tk.W)

        # Menu pour choisir la projection
        self.projection_var = tk.StringVar()
        self.projection_var.set("EPSG:3943")  # Projection par défaut
        self.projection_menu = tk.OptionMenu(self, self.projection_var, 
                                             "EPSG:3943", "EPSG:3944", "EPSG:3945", "EPSG:3946", 
                                             "EPSG:3947", "EPSG:3948", "EPSG:3949", "EPSG:3950", 
                                             "EPSG:4326", "Local")
        self.projection_menu.grid(row=4, column=1, padx=10, pady=5, sticky=tk.W)

        # Bouton pour parcourir et sélectionner le fichier CSV
        self.csv_button = self.create_button("Parcourir Position", self.browse_csv, row=5)

        # Bouton pour parcourir et sélectionner le dossier des images
        self.image_button = self.create_button("Parcourir Images", self.browse_images, row=6)

        # Bouton pour exécuter le script
        self.run_button = self.create_button("Exécuter le script", self.run_script, row=7)

    def create_entry(self, label_text, row):
        label = tk.Label(self, text=label_text)
        label.grid(row=row, column=0, padx=10, pady=5, sticky=tk.W)

        entry = tk.Entry(self, width=50)
        entry.grid(row=row, column=1, padx=10, pady=5)
        return entry

    def create_button(self, button_text, command, row):
        button = tk.Button(self, text=button_text, command=command)
        button.grid(row=row, column=0, columnspan=2, padx=10, pady=10)
        return button

    def browse_csv(self):
        file_paths = filedialog.askopenfilenames(filetypes=[("CSV Files", "*.csv")])
        self.csv_path_entry.delete(0, tk.END)
        
        # On affiche la liste des chemins séparés par un point-virgule
        self.csv_path_entry.insert(0, ";".join(file_paths))


    def browse_images(self):
        dir_path = filedialog.askdirectory()
        self.image_path_entry.delete(0, tk.END)
        self.image_path_entry.insert(0, dir_path)

    def run_script(self):
        csv_paths = self.csv_path_entry.get().split(";")
        image_path = self.image_path_entry.get()
        device = self.device_var.get()
        projection = self.projection_var.get()
        correction_angle = self.correction_angle.get()
        correction_angle = float(correction_angle)

        if projection == "Local":
            projection = "EPSG:32631"

        # Vérifier les chemins
        if not csv_paths or not image_path or all(p.strip() == "" for p in csv_paths):
            messagebox.showerror("Erreur", "Veuillez spécifier tous les chemins.")
            return

        for csv_path in csv_paths:
            if csv_path.strip() != "":
                self.calcule_image(csv_path.strip(), image_path, device, projection, correction_angle)
        # Afficher un message de succès
        messagebox.showinfo("Succès", "Script exécuté avec succès.")

    def calcule_image(self, csv_path, image_path, devise, projection, correction_angle):
        # Lecture du fichier CSV
        df = pd.read_csv(csv_path, delimiter=';', encoding='utf-8')

        # === Patch pour création du sous-dossier ===
        csv_basename = os.path.splitext(os.path.basename(csv_path))[0]
        output_dir = os.path.join(image_path, csv_basename)
        os.makedirs(output_dir, exist_ok=True)
        # ===========================================


        if devise == "MX50":
            # Séparer les données de la première colonne en utilisant la tabulation comme délimiteur
            df = df.iloc[:, 0].str.split('\t', expand=True)

            # Nommer les colonnes selon le format de vos données
            df.columns = [
                'gps_seconds[s]', 'file_name', 'latitude[deg]', 'longitude[deg]',
                'altitude_ellipsoidal[m]', 'roll[deg]', 'pitch[deg]', 'heading[deg]',
                'projectedX[m]', 'projectedY[m]', 'projectedZ[m]'
            ]

            for index, row in df.iterrows():
                nom_image = row['file_name']
                coord_x = float(row['longitude[deg]'])
                coord_y = float(row['latitude[deg]'])
                altitude = float(row['altitude_ellipsoidal[m]'])
                heading = float(row['heading[deg]'])

                # Convert altitude to fraction
                altitude_fraction = Fraction(altitude).limit_denominator()
                altitude_num = altitude_fraction.numerator
                altitude_denom = altitude_fraction.denominator

                # Convert coordinates to degrees, minutes, seconds
                lat_deg, lat_min = divmod(abs(coord_y), 1)
                lat_min, lat_sec = divmod(lat_min * 60, 1)
                lat_sec *= 60
                lon_deg, lon_min = divmod(abs(coord_x), 1)
                lon_min, lon_sec = divmod(lon_min * 60, 1)
                lon_sec *= 60
                chemin_image = os.path.join(str(image_path), nom_image.replace(".jpg", ""))
                try:
                    image = Image.open(chemin_image + ".jpg")
                    heading = heading % 360

                    exif_dict = {
                        piexif.GPSIFD.GPSLatitudeRef: 'N' if coord_y >= 0 else 'S',
                        piexif.GPSIFD.GPSLatitude: ((int(lat_deg), 1), (int(lat_min), 1), (int(lat_sec * 100), 100)),
                        piexif.GPSIFD.GPSLongitudeRef: 'E' if coord_x >= 0 else 'W',
                        piexif.GPSIFD.GPSLongitude: ((int(lon_deg), 1), (int(lon_min), 1), (int(lon_sec * 100), 100)),
                        piexif.GPSIFD.GPSAltitude: (altitude_num, altitude_denom),
                        piexif.GPSIFD.GPSImgDirectionRef: 'T',
                        piexif.GPSIFD.GPSImgDirection: (int(heading * 100), 100),
                    }

                    exif_bytes = piexif.dump({"GPS": exif_dict})
                    new_image_path = os.path.join(output_dir, os.path.basename(chemin_image + ".jpg"))
                    image.save(new_image_path, exif=exif_bytes)
                    print(f"Coordonnées et orientation ajoutées à {nom_image}.jpg")
                except Exception as e:
                    print(f"Erreur lors du traitement de {nom_image}.jpg : {e}")

        elif devise == 'VLX':
            transformer_to_CC = Transformer.from_crs(projection, "EPSG:4326", always_xy=True)

            def quaternion_to_rotation_matrix(quaternion):
                qw, qx, qy, qz = quaternion
                rotation_matrix = np.array([
                    [1 - 2 * qy ** 2 - 2 * qz ** 2, 2 * qx * qy - 2 * qw * qz, 2 * qx * qz + 2 * qw * qy],
                    [2 * qx * qy + 2 * qw * qz, 1 - 2 * qx ** 2 - 2 * qz ** 2, 2 * qy * qz - 2 * qw * qx],
                    [2 * qx * qz - 2 * qw * qy, 2 * qy * qz + 2 * qw * qx, 1 - 2 * qx ** 2 - 2 * qy ** 2]
                ])
                return rotation_matrix

            def calculate_orientation_angle(quaternion, width, height):
                rotation_matrix = quaternion_to_rotation_matrix(quaternion)
                orientation_angle = np.arctan2(rotation_matrix[0, 1], rotation_matrix[0, 0])
                orientation_angle_adjusted = orientation_angle + np.arctan2(height, width)
                orientation_angle_deg = np.degrees(orientation_angle_adjusted) % 360
                return orientation_angle_deg

            def calculate_north_angle(pano_pos_x, pano_pos_y):
                pano_pos_x = float(pano_pos_x)
                pano_pos_y = float(pano_pos_y)
                north_angle_rad = np.arctan2(pano_pos_y, pano_pos_x)
                north_angle_deg = np.degrees
                north_angle_deg = np.degrees(north_angle_rad) % 360
                return north_angle_deg

            for index, row in df.iterrows():
                nom_image = row[' filename']
                coord_x = row[' pano_pos_x']
                coord_y = row[' pano_pos_y']
                altitude = row[' pano_pos_z']
                quaternion = [row[' pano_ori_w'], row[' pano_ori_x'], row[' pano_ori_y'], row[' pano_ori_z']]
                center_lon, center_lat = transformer_to_CC.transform(coord_x, coord_y)
                north_angle_deg = calculate_north_angle(coord_x, coord_y)

                orientation_angle = calculate_orientation_angle(quaternion, 8192, 4096)
                orientation_angle_with_north = (orientation_angle + north_angle_deg + correction_angle) % 360

                # Convertir les coordonnées en degrés, minutes, secondes
                lat_deg, lat_min = divmod(abs(center_lat), 1)
                lat_min, lat_sec = divmod(lat_min * 60, 1)
                lat_sec *= 60
                lon_deg, lon_min = divmod(abs(center_lon), 1)
                lon_min, lon_sec = divmod(lon_min * 60, 1)
                lon_sec *= 60

                altitude_fraction = Fraction(altitude).limit_denominator()
                altitude_num = altitude_fraction.numerator
                altitude_denom = altitude_fraction.denominator
                nom_image = nom_image.replace(" ", "")
                chemin_image = os.path.join(image_path, nom_image.replace(".jpg", ""))

                try:
                    image = Image.open(chemin_image + ".jpg")

                    exif_dict = {
                        piexif.GPSIFD.GPSLatitudeRef: 'N' if center_lat >= 0 else 'S',
                        piexif.GPSIFD.GPSLatitude: ((int(lat_deg), 1), (int(lat_min), 1), (int(lat_sec * 100), 100)),
                        piexif.GPSIFD.GPSLongitudeRef: 'E' if center_lon >= 0 else 'W',
                        piexif.GPSIFD.GPSLongitude: ((int(lon_deg), 1), (int(lon_min), 1), (int(lon_sec * 100), 100)),
                        piexif.GPSIFD.GPSAltitude: (altitude_num, altitude_denom),
                        piexif.GPSIFD.GPSImgDirectionRef: 'T',
                        piexif.GPSIFD.GPSImgDirection: (int(orientation_angle_with_north * 100), 100)
                    }

                    exif_bytes = piexif.dump({"GPS": exif_dict})
                    new_image_path = os.path.join(output_dir, os.path.basename(chemin_image + ".jpg"))
                    image.save(new_image_path, exif=exif_bytes)
                    print(f"Coordonnées ajoutées à {nom_image}.jpg")
                except Exception as e:
                    print(f"Erreur lors du traitement de {nom_image} : {e}")

        elif devise == "MS-96":
            transformer_to_CC = Transformer.from_crs(projection, "EPSG:4326", always_xy=True)

            # Utilisation du format de données d'entrée : ImageName ; Timestamp ; x ; y ; z ; roll ; pitch ; yaw
            df.columns = ['file_name', 'Timestamp', 'projectedX', 'projectedY', 'altitude', 'roll', 'pitch', 'yaw']

            # Fonction pour normaliser le Yaw dans la plage [0, 360]
            def normalize_yaw(yaw):
                """
                Normalise le Yaw dans la plage [0, 360].
                """
                  # Rendre le Yaw positif dans la plage [0, 360]
                if yaw < 0:
                     normalized_yaw=-yaw

                else:
                    return -yaw
                return normalized_yaw

            # Fonction pour construire la matrice de rotation à partir de Roll, Pitch et Yaw
            def euler_to_quaternion(roll, pitch, yaw):
                """
                Convertir les angles Euler (roll, pitch, yaw) en quaternion.
                """
            
                cy = np.cos(yaw * 0.5)
                sy = np.sin(yaw * 0.5)
                cp = np.cos(pitch * 0.5)
                sp = np.sin(pitch * 0.5)
                cr = np.cos(roll * 0.5)
                sr = np.sin(roll * 0.5)

                q_w = cr * cp * cy + sr * sp * sy
                q_x = sr * cp * cy - cr * sp * sy
                q_y = cr * sp * cy + sr * cp * sy
                q_z = cr * cp * sy - sr * sp * cy

                return q_w, q_x, q_y, q_z

            def quaternion_to_euler(q_w, q_x, q_y, q_z):
                """
                Convertir un quaternion en angles Euler (roll, pitch, yaw).
                """
                # Roll (rotation autour de l'axe X)
                sinr_cosp = 2 * (q_w * q_x + q_y * q_z)
                cosr_cosp = 1 - 2 * (q_x * q_x + q_y * q_y)
                roll = np.arctan2(sinr_cosp, cosr_cosp)

                # Pitch (rotation autour de l'axe Y)
                sinp = 2 * (q_w * q_y - q_z * q_x)
                if np.abs(sinp) >= 1:
                    pitch = np.sign(sinp) * np.pi / 2  # 90° si hors de portée
                else:
                    pitch = np.arcsin(sinp)

                # Yaw (rotation autour de l'axe Z)
                siny_cosp = 2 * (q_w * q_z + q_x * q_y)
                cosy_cosp = 1 - 2 * (q_y * q_y + q_z * q_z)
                yaw = np.arctan2(siny_cosp, cosy_cosp)

                return roll, pitch, yaw

            # Fonction pour calculer l'angle d'orientation à partir de la matrice de rotation
            def calculate_orientation_angle_from_matrix(rotation_matrix):
                """
                Calculer l'angle d'orientation en fonction de la matrice de rotation.
                """
                orientation_angle = np.arctan2(rotation_matrix[1, 0], rotation_matrix[0, 0])
                orientation_angle_deg = np.degrees(orientation_angle) % 360
                return orientation_angle_deg

            # Fonction pour calculer l'angle nord à partir des coordonnées projetées X et Y
            def calculate_north_angle(projected_x, projected_y):
                north_angle_rad = np.arctan2(float(projected_y), float(projected_x))
                return np.degrees(north_angle_rad) % 360

            # Itérer sur les lignes du DataFrame
            for index, row in df.iterrows():
                nom_image = row['file_name']
                coord_x = float(row['projectedX'])
                coord_y = float(row['projectedY'])
                altitude = float(row['altitude'])
                roll = np.radians(float(row['roll']))   # Conversion en radians pour les calculs
                pitch = np.radians(float(row['pitch'])) # Conversion en radians pour les calculs
                yaw = np.radians(float(row['yaw']))     # Conversion en radians pour les calculs
                center_lon, center_lat = transformer_to_CC.transform(coord_x, coord_y)

                # Reverse the direction of rotation if yaw is negative
                yaw=normalize_yaw(yaw)


                # Convertir les angles Euler (roll, pitch, yaw) en quaternion
                q_w, q_x, q_y, q_z = euler_to_quaternion(roll, pitch, yaw)

                # Convertir le quaternion en angles Euler pour vérification
                _, _, new_yaw = quaternion_to_euler(q_w, q_x, q_y, q_z)

                # Calcul de l'angle d'orientation à partir de la matrice de rotation
                orientation_angle_deg = np.degrees(new_yaw) % 360

                # Calcul de l'angle nord
                north_angle_deg = calculate_north_angle(coord_x, coord_y)

                # Si le yaw est négatif, ne pas appliquer la correction nord
                orientation_angle_with_north = (orientation_angle_deg ) % 360

                # Convertir les coordonnées en degrés, minutes, secondes
                lat_deg, lat_min = divmod(abs(center_lat), 1)
                lat_min, lat_sec = divmod(lat_min * 60, 1)
                lat_sec *= 60
                lon_deg, lon_min = divmod(abs(center_lon), 1)
                lon_min, lon_sec = divmod(lon_min * 60, 1)
                lon_sec *= 60

                # Convertir l'altitude en fraction
                altitude_fraction = Fraction(altitude).limit_denominator()
                altitude_num = altitude_fraction.numerator
                altitude_denom = altitude_fraction.denominator

                # Sauvegarder les résultats dans l'image
                nom_image = nom_image.replace(" ", "")
                chemin_image = os.path.join(image_path, nom_image)

                try:
                    image = Image.open(chemin_image)

                    exif_dict = {
                        piexif.GPSIFD.GPSLatitudeRef: 'N' if center_lat >= 0 else 'S',
                        piexif.GPSIFD.GPSLatitude: ((int(lat_deg), 1), (int(lat_min), 1), (int(lat_sec * 100), 100)),
                        piexif.GPSIFD.GPSLongitudeRef: 'E' if center_lon >= 0 else 'W',
                        piexif.GPSIFD.GPSLongitude: ((int(lon_deg), 1), (int(lon_min), 1), (int(lon_sec * 100), 100)),
                        piexif.GPSIFD.GPSAltitude: (altitude_num, altitude_denom),
                        piexif.GPSIFD.GPSImgDirectionRef: 'T',
                        piexif.GPSIFD.GPSImgDirection: (int(orientation_angle_with_north * 100), 100)  # Orientation corrigée
                    }

                    exif_bytes = piexif.dump({"GPS": exif_dict})
                    new_image_path = os.path.join(output_dir, os.path.basename(chemin_image))
                    image.save(new_image_path, exif=exif_bytes)
                    print(f"Coordonnées et orientation ajoutées à {nom_image}")
                except Exception as e:
                    print(f"Erreur lors du traitement de {nom_image} : {e}")

        elif devise == "X9/X7/TX8":
            transformer_to_CC = Transformer.from_crs(projection, "EPSG:4326", always_xy=True)

            # Séparer les données de la première colonne en utilisant la virgule comme délimiteur
            df = df.iloc[:, 0].str.split(',', expand=True)

            # Renommer les colonnes après séparation
            df.columns = ['filename', 'x', 'y', 'z', 'qx', 'qy', 'qz', 'qw']

            # Convertir les colonnes 'x', 'y', 'z', 'qx', 'qy', 'qz', 'qw' en nombres flottants
            numeric_columns = ['x', 'y', 'z', 'qx', 'qy', 'qz', 'qw']
            df[numeric_columns] = df[numeric_columns].apply(pd.to_numeric, errors='coerce')

            def quaternion_to_rotation_matrix(quaternion):
                qx, qy, qz, qw = quaternion
                rotation_matrix = np.array([
                    [1 - 2 * qy ** 2 - 2 * qz ** 2, 2 * qx * qy - 2 * qw * qz, 2 * qx * qz + 2 * qw * qy],
                    [2 * qx * qy + 2 * qw * qz, 1 - 2 * qx ** 2 - 2 * qz ** 2, 2 * qy * qz - 2 * qw * qx],
                    [2 * qx * qz - 2 * qw * qy, 2 * qy * qz + 2 * qw * qx, 1 - 2 * qx ** 2 - 2 * qy ** 2]
                ])
                return rotation_matrix
            
            def calculate_orientation_angle(quaternion, width, height):
                rotation_matrix = quaternion_to_rotation_matrix(quaternion)
                orientation_angle = np.arctan2(rotation_matrix[0, 1], rotation_matrix[0, 0])
                orientation_angle_adjusted = orientation_angle + np.arctan2(height, width)
                orientation_angle_deg = np.degrees(orientation_angle_adjusted) % 360
                return orientation_angle_deg

            def calculate_north_angle(pano_pos_x, pano_pos_y):
                pano_pos_x = float(pano_pos_x)
                pano_pos_y = float(pano_pos_y)
                north_angle_rad = np.arctan2(pano_pos_y, pano_pos_x)
                north_angle_deg = np.degrees
                north_angle_deg = np.degrees(north_angle_rad) % 360
                return north_angle_deg
                
            for index, row in df.iterrows():
                nom_image = row['filename']
                coord_x = row['x']
                coord_y = row['y']
                altitude = row['z']
                quaternion = [row['qx'], row['qy'], row['qz'], row['qw']]
                center_lon, center_lat = transformer_to_CC.transform(coord_x, coord_y)
                north_angle_deg = calculate_north_angle(coord_x, coord_y)

                orientation_angle = calculate_orientation_angle(quaternion, 12192, 6096)
                orientation_angle_with_north = (orientation_angle + north_angle_deg + correction_angle) % 360

                 # Convertir les coordonnées en degrés, minutes, secondes
                lat_deg, lat_min = divmod(abs(center_lat), 1)
                lat_min, lat_sec = divmod(lat_min * 60, 1)
                lat_sec *= 60
                lon_deg, lon_min = divmod(abs(center_lon), 1)
                lon_min, lon_sec = divmod(lon_min * 60, 1)
                lon_sec *= 60

                altitude_fraction = Fraction(altitude).limit_denominator()
                altitude_num = altitude_fraction.numerator
                altitude_denom = altitude_fraction.denominator
                nom_image = nom_image.replace(" ", "")
                chemin_image = os.path.join(image_path, nom_image.replace(".jpg", ""))

                try:
                    image = Image.open(chemin_image + ".jpg")

                    exif_dict = {
                        piexif.GPSIFD.GPSLatitudeRef: 'N' if center_lat >= 0 else 'S',
                        piexif.GPSIFD.GPSLatitude: ((int(lat_deg), 1), (int(lat_min), 1), (int(lat_sec * 100), 100)),
                        piexif.GPSIFD.GPSLongitudeRef: 'E' if center_lon >= 0 else 'W',
                        piexif.GPSIFD.GPSLongitude: ((int(lon_deg), 1), (int(lon_min), 1), (int(lon_sec * 100), 100)),
                        piexif.GPSIFD.GPSAltitude: (altitude_num, altitude_denom),
                        piexif.GPSIFD.GPSImgDirectionRef: 'T',
                        piexif.GPSIFD.GPSImgDirection: (int(orientation_angle_with_north * 100), 100)
                    }

                    exif_bytes = piexif.dump({"GPS": exif_dict})
                    new_image_path = os.path.join(output_dir, os.path.basename(chemin_image + ".jpg"))
                    image.save(new_image_path, exif=exif_bytes)
                    print(f"Coordonnées ajoutées à {nom_image}.jpg")
                except Exception as e:
                    print(f"Erreur lors du traitement de {nom_image} : {e}")


            







app = App()
app.mainloop()
