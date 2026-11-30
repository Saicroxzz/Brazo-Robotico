"""
Prueba de cámara y detección de colores (NO necesita Arduino).

Requisitos:  pip install opencv-python numpy

Teclas:
  q      -> salir
  h      -> imprime el HSV promedio del recuadro
  m      -> alterna entre ver la cámara y ver las máscaras de cada color
  1-5    -> en modo máscara, elige el color (1=R 2=O 3=Y 4=G 5=B)
  c      -> prueba otro índice de cámara (0,1,2,3...)
"""

import cv2
import numpy as np

INDICE_CAMARA = 1
ROI = (220, 140, 200, 200)   # x, y, ancho, alto (igual que en el programa principal)
UMBRAL_AREA = 0.12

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
CODIGOS = list(COLORES.keys())


def mascara_color(hsv, rangos):
    mask = np.zeros(hsv.shape[:2], dtype=np.uint8)
    for bajo, alto in rangos:
        mask |= cv2.inRange(hsv, np.array(bajo), np.array(alto))
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return mask


def abrir(indice):
    cam = cv2.VideoCapture(indice)
    return cam if cam.isOpened() else None


def main():
    indice = INDICE_CAMARA
    cam = abrir(indice)
    if cam is None:
        print(f"No abre la cámara {indice}. Presiona 'c' para probar otra.")
    ver_mascara = False
    color_mask = 0
    x, y, w, h = ROI

    while True:
        if cam is None:
            frame = np.zeros((480, 640, 3), np.uint8)
            cv2.putText(frame, f"Sin camara (indice {indice}). Pulsa 'c'", (20, 240),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
        else:
            ok, frame = cam.read()
            if not ok:
                frame = np.zeros((480, 640, 3), np.uint8)
                cv2.putText(frame, "Sin imagen", (20, 240),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)

        roi = frame[y:y + h, x:x + w]
        hsv = cv2.cvtColor(cv2.GaussianBlur(roi, (7, 7), 0), cv2.COLOR_BGR2HSV)
        total = hsv.shape[0] * hsv.shape[1]

        # Porcentaje de cada color dentro del recuadro
        porcentajes = {}
        for cod, d in COLORES.items():
            m = mascara_color(hsv, d["rangos"])
            porcentajes[cod] = cv2.countNonZero(m) / total

        mejor = max(porcentajes, key=porcentajes.get)
        detectado = mejor if porcentajes[mejor] >= UMBRAL_AREA else None

        # ---- Dibujo ----
        vista = frame.copy()
        col = COLORES[detectado]["bgr"] if detectado else (200, 200, 200)
        cv2.rectangle(vista, (x, y), (x + w, y + h), col, 2)
        titulo = COLORES[detectado]["nombre"] if detectado else "Sin lapiz"
        cv2.putText(vista, titulo, (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.9, col, 2)

        # Panel de porcentajes
        for i, cod in enumerate(CODIGOS):
            p = porcentajes[cod]
            texto = f"{COLORES[cod]['nombre']}: {p:5.1%}"
            cv2.putText(vista, texto, (10, 25 + i * 24), cv2.FONT_HERSHEY_SIMPLEX,
                        0.6, COLORES[cod]["bgr"], 2)
            cv2.rectangle(vista, (150, 12 + i * 24), (150 + int(p * 300), 26 + i * 24),
                          COLORES[cod]["bgr"], -1)

        cv2.imshow("Prueba de camara", vista)

        if ver_mascara:
            cod = CODIGOS[color_mask]
            mask_full = mascara_color(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV),
                                      COLORES[cod]["rangos"])
            resultado = cv2.bitwise_and(frame, frame, mask=mask_full)
            cv2.putText(resultado, f"Mascara: {COLORES[cod]['nombre']}", (10, 25),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
            cv2.imshow("Mascara", resultado)
        else:
            if cv2.getWindowProperty("Mascara", cv2.WND_PROP_VISIBLE) >= 0:
                cv2.destroyWindow("Mascara")

        tecla = cv2.waitKey(1) & 0xFF
        if tecla == ord("q"):
            break
        elif tecla == ord("m"):
            ver_mascara = not ver_mascara
        elif ord("1") <= tecla <= ord("5"):
            color_mask = tecla - ord("1")
            ver_mascara = True
        elif tecla == ord("h"):
            prom = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV).reshape(-1, 3).mean(axis=0).astype(int)
            print(f"HSV promedio del recuadro: H={prom[0]} S={prom[1]} V={prom[2]}")
        elif tecla == ord("c"):
            if cam is not None:
                cam.release()
            indice = (indice + 1) % 5
            cam = abrir(indice)
            print("Probando cámara índice", indice, "->", "OK" if cam else "no disponible")

    if cam is not None:
        cam.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
