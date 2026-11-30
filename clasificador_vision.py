"""
Clasificador de lápices de colores - Visión + control del brazo
Requisitos:  pip install opencv-python numpy pyserial

La cámara del celular se usa como webcam USB (DroidCam, Iriun, Camo, etc.)
y el Arduino se comunica por el puerto serial.

Teclas:
  q  -> salir
  h  -> imprimir el valor HSV promedio de la zona (para calibrar rangos)
  p  -> pausar / reanudar la clasificación
"""

import time
import cv2
import numpy as np
import serial

# ================== CONFIGURACIÓN ==================
PUERTO_ARDUINO = "COM5"     # Linux/Mac: "/dev/ttyACM0" o "/dev/ttyUSB0"
BAUDIOS = 9600
INDICE_CAMARA = 1           # prueba 0, 1, 2... hasta ver la cámara del celular

# Zona de análisis (ROI) donde queda el lápiz: x, y, ancho, alto (píxeles)
ROI = (220, 140, 200, 200)

# Porcentaje mínimo de píxeles del ROI que debe tener el color para aceptarlo
UMBRAL_AREA = 0.12
# Fotogramas consecutivos con el mismo color antes de actuar
FRAMES_ESTABLE = 15
# Espera máxima (s) a que el brazo termine
TIMEOUT_BRAZO = 40

# Rangos HSV (OpenCV: H 0-179, S 0-255, V 0-255). AJUSTAR según tu luz.
# Cada color puede tener varios rangos (el rojo cruza el 0/179).
COLORES = {
    "R": {"nombre": "Rojo",     "bgr": (0, 0, 255),
          "rangos": [((0, 120, 70), (8, 255, 255)),
                     ((172, 120, 70), (179, 255, 255))]},
    "O": {"nombre": "Naranja",  "bgr": (0, 128, 255),
          "rangos": [((9, 130, 100), (20, 255, 255))]},
    "Y": {"nombre": "Amarillo", "bgr": (0, 255, 255),
          "rangos": [((21, 100, 100), (35, 255, 255))]},
    "G": {"nombre": "Verde",    "bgr": (0, 200, 0),
          "rangos": [((40, 70, 50), (85, 255, 255))]},
    "B": {"nombre": "Azul",     "bgr": (255, 100, 0),
          "rangos": [((95, 100, 50), (130, 255, 255))]},
}
# ===================================================


def mascara_color(hsv, rangos):
    mask = np.zeros(hsv.shape[:2], dtype=np.uint8)
    for bajo, alto in rangos:
        mask |= cv2.inRange(hsv, np.array(bajo), np.array(alto))
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return mask


def detectar_color(roi_bgr):
    """Devuelve (codigo, porcentaje) del color dominante o (None, 0)."""
    blur = cv2.GaussianBlur(roi_bgr, (7, 7), 0)
    hsv = cv2.cvtColor(blur, cv2.COLOR_BGR2HSV)
    total = hsv.shape[0] * hsv.shape[1]
    mejor, mejor_pct = None, 0.0
    for codigo, datos in COLORES.items():
        pct = cv2.countNonZero(mascara_color(hsv, datos["rangos"])) / total
        if pct > mejor_pct:
            mejor, mejor_pct = codigo, pct
    if mejor_pct >= UMBRAL_AREA:
        return mejor, mejor_pct
    return None, mejor_pct


def esperar_respuesta(arduino, esperado="DONE", timeout=TIMEOUT_BRAZO):
    inicio = time.time()
    while time.time() - inicio < timeout:
        linea = arduino.readline().decode(errors="ignore").strip()
        if linea:
            print("Arduino:", linea)
        if linea == esperado:
            return True
        if linea == "ERR":
            return False
    return False


def main():
    # --- Arduino ---
    arduino = serial.Serial(PUERTO_ARDUINO, BAUDIOS, timeout=1)
    time.sleep(2)  # el Arduino se reinicia al abrir el puerto
    esperar_respuesta(arduino, "READY", 5)
    print("Arduino conectado.")

    # --- Cámara ---
    cam = cv2.VideoCapture(INDICE_CAMARA)
    if not cam.isOpened():
        print("No se pudo abrir la cámara. Cambia INDICE_CAMARA.")
        return

    x, y, w, h = ROI
    ultimo, contador = None, 0
    pausa = False
    esperando_vacio = False   # tras clasificar, espera a que se retire el lápiz
    total = {k: 0 for k in COLORES}

    while True:
        ok, frame = cam.read()
        if not ok:
            print("Sin imagen de la cámara.")
            break

        roi = frame[y:y + h, x:x + w]
        codigo, pct = detectar_color(roi)

        # ---- Lógica de decisión ----
        if not pausa:
            if esperando_vacio:
                if codigo is None:
                    esperando_vacio = False
                    ultimo, contador = None, 0
            elif codigo is None:
                ultimo, contador = None, 0
            else:
                if codigo == ultimo:
                    contador += 1
                else:
                    ultimo, contador = codigo, 1

                if contador >= FRAMES_ESTABLE:
                    nombre = COLORES[codigo]["nombre"]
                    print(f"Color detectado: {nombre} ({pct:.0%}) -> enviando al brazo")
                    arduino.reset_input_buffer()
                    arduino.write(f"PICK:{codigo}\n".encode())
                    if esperar_respuesta(arduino):
                        total[codigo] += 1
                        print("Conteo:", {COLORES[k]["nombre"]: v for k, v in total.items()})
                    else:
                        print("El brazo no confirmó la operación.")
                    esperando_vacio = True
                    ultimo, contador = None, 0
                    # descartar fotogramas viejos del buffer de la cámara
                    for _ in range(5):
                        cam.read()

        # ---- Interfaz ----
        color_caja = COLORES[codigo]["bgr"] if codigo else (200, 200, 200)
        cv2.rectangle(frame, (x, y), (x + w, y + h), color_caja, 2)
        texto = COLORES[codigo]["nombre"] if codigo else "Sin lapiz"
        if pausa:
            texto += " [PAUSA]"
        cv2.putText(frame, texto, (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color_caja, 2)
        cv2.imshow("Clasificador de lapices", frame)

        tecla = cv2.waitKey(1) & 0xFF
        if tecla == ord("q"):
            break
        elif tecla == ord("p"):
            pausa = not pausa
        elif tecla == ord("h"):
            hsv_roi = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
            print("HSV promedio del ROI:", hsv_roi.reshape(-1, 3).mean(axis=0).astype(int))

    cam.release()
    cv2.destroyAllWindows()
    arduino.write(b"HOME\n")
    arduino.close()


if __name__ == "__main__":
    main()
