"""
Clasificador automático de cubos de colores con cámara de iPhone (Safari) y brazo Arduino:
  - Lado IZQUIERDO de la cámara: 3 zonas de inicio donde se colocan los cubos (0=Arriba, 1=Medio, 2=Abajo).
  - Lado DERECHO de la cámara:  3 recipientes por color (Y=Amarillo arriba, B=Azul medio, R=Rojo abajo).
  - Al detectar cubos en las zonas de inicio, el brazo los recoge automáticamente uno a uno,
    los lleva a su recipiente del mismo color y regresa a reposo (HOME) quedando detenido
    cuando ya no quedan cubos por clasificar.

Requisitos:
  pip install opencv-python numpy aiohttp pyserial

Uso:
  1. Sube mov_robot.ino al Arduino UNO (COM5) y cierra el Monitor Serie de Arduino IDE.
  2. Ejecuta:  py clasificador_iphone.py
  3. Abre en Safari del iPhone:  https://<IP>:8443  y pulsa "Iniciar cámara".

Teclas en la PC:
  q  -> salir (envía HOME al brazo)
  p  -> pausar / reanudar
  h  -> imprimir HSV promedio de las 3 zonas izquierdas
"""

import threading
import time

import cv2
import numpy as np
import serial

from clasificador_vision import (
    BAUDIOS,
    COLORES,
    FRAMES_ESTABLE,
    PUERTO_ARDUINO,
    UMBRAL_AREA,
    esperar_respuesta,
    mascara_color,
)
from ejecutar_camara_iphone import (
    HTML_PATH,
    PUERTO,
    EstadoCamara,
    asegurar_certificado,
    iniciar_servidor,
    obtener_ips_locales,
    pantalla_espera,
)

# Colores válidos para los cubos (mismo orden visual que los recipientes: Arriba, Medio, Abajo)
COLORES_CUBO = ("Y", "B", "R")

# Zonas normalizadas (x1, y1, x2, y2) relativas al tamaño del frame
# Izquierda: 3 puntos de inicio para recoger cubos (cualquier color en cualquier zona)
ZONAS_INICIO_NORM = (
    (0.08, 0.12, 0.24, 0.32),  # Zona 0 (Arriba)
    (0.08, 0.39, 0.24, 0.59),  # Zona 1 (Medio)
    (0.08, 0.66, 0.24, 0.86),  # Zona 2 (Abajo)
)

# Derecha: 3 recipientes de destino según el color del cubo
RECIPIENTES_NORM = {
    "Y": (0.64, 0.10, 0.82, 0.34),  # Amarillo (Arriba)
    "B": (0.64, 0.38, 0.82, 0.60),  # Azul     (Medio)
    "R": (0.64, 0.64, 0.82, 0.88),  # Rojo     (Abajo)
}

CSS_COLOR = {
    "Y": "#facc15",
    "B": "#3b82f6",
    "R": "#ef4444",
}


def rect_px(norm_box: tuple[float, float, float, float], shape: tuple[int, ...]) -> tuple[int, int, int, int]:
    """Convierte (x1, y1, x2, y2) normalizado a (x, y, w, h) en píxeles."""
    alto, ancho = shape[:2]
    x1 = max(0, int(norm_box[0] * ancho))
    y1 = max(0, int(norm_box[1] * alto))
    x2 = min(ancho, int(norm_box[2] * ancho))
    y2 = min(alto, int(norm_box[3] * alto))
    return x1, y1, max(1, x2 - x1), max(1, y2 - y1)


def detectar_color_cubo(roi_bgr: np.ndarray) -> tuple[str | None, float]:
    """Devuelve (codigo, porcentaje) entre Amarillo (Y), Azul (B) y Rojo (R)."""
    if roi_bgr.size == 0:
        return None, 0.0
    blur = cv2.GaussianBlur(roi_bgr, (7, 7), 0)
    hsv = cv2.cvtColor(blur, cv2.COLOR_BGR2HSV)
    total = hsv.shape[0] * hsv.shape[1]
    if total == 0:
        return None, 0.0

    mejor, mejor_pct = None, 0.0
    for codigo in COLORES_CUBO:
        pct = cv2.countNonZero(mascara_color(hsv, COLORES[codigo]["rangos"])) / total
        if pct > mejor_pct:
            mejor, mejor_pct = codigo, pct

    if mejor_pct >= UMBRAL_AREA:
        return mejor, mejor_pct
    return None, mejor_pct


class ControlBrazo:
    """Ejecuta comandos MOVE:<zona>:<color> hacia el Arduino en un hilo separado."""

    def __init__(self, puerto: str, baudios: int) -> None:
        self.arduino = serial.Serial(puerto, baudios, timeout=1)
        time.sleep(2)  # El Arduino UNO se reinicia al abrir el puerto serial
        esperar_respuesta(self.arduino, "READY", 5)
        self.lock = threading.Lock()
        self.ocupado = False
        self.zona_activa: int | None = None
        self.color_activo: str | None = None
        self.total = {k: 0 for k in COLORES_CUBO}

    def esta_ocupado(self) -> bool:
        with self.lock:
            return self.ocupado

    def estado_activo(self) -> tuple[bool, int | None, str | None]:
        with self.lock:
            return self.ocupado, self.zona_activa, self.color_activo

    def obtener_totales(self) -> dict[str, int]:
        with self.lock:
            return dict(self.total)

    def enviar_move(self, zona_idx: int, codigo: str) -> bool:
        with self.lock:
            if self.ocupado:
                return False
            self.ocupado = True
            self.zona_activa = zona_idx
            self.color_activo = codigo

        def tarea() -> None:
            ok = False
            try:
                self.arduino.reset_input_buffer()
                self.arduino.write(f"MOVE:{zona_idx}:{codigo}\n".encode())
                ok = esperar_respuesta(self.arduino)
            except serial.SerialException as exc:
                print("Error serial con Arduino:", exc)

            with self.lock:
                self.ocupado = False
                self.zona_activa = None
                self.color_activo = None
                if ok:
                    self.total[codigo] += 1
                    print("Conteo:", {COLORES[k]["nombre"]: v for k, v in self.total.items()})
                else:
                    print("El brazo no confirmó la operación (timeout o ERR).")

        threading.Thread(target=tarea, daemon=True).start()
        return True

    def cerrar(self) -> None:
        try:
            self.arduino.write(b"HOME\n")
        except serial.SerialException:
            pass
        try:
            self.arduino.close()
        except serial.SerialException:
            pass


def actualizar_overlay_iphone(
    estado: EstadoCamara,
    nombre_estado: str,
    zonas_px: list[tuple[int, int, int, int]],
    detectados: list[tuple[str | None, float]],
    bins_px: dict[str, tuple[int, int, int, int]],
    zona_activa: int | None,
) -> None:
    """Envía al iPhone los 6 recuadros del mapa para dibujarlos sobre la vista de Safari."""
    boxes = []
    for idx, rect in enumerate(zonas_px):
        cod, _ = detectados[idx]
        boxes.append({
            "rect": list(rect),
            "color": CSS_COLOR[cod] if cod else "#cbd5e1",
            "label": f"Cubo {idx + 1}: {COLORES[cod]['nombre']}" if cod else f"Cubo {idx + 1}",
            "dashed": cod is None,
            "active": idx == zona_activa,
        })
    for cod in COLORES_CUBO:
        boxes.append({
            "rect": list(bins_px[cod]),
            "color": CSS_COLOR[cod],
            "label": f"Recip. {COLORES[cod]['nombre']}",
            "dashed": False,
            "active": False,
        })
    with estado.lock:
        frame = estado.frame
        shape = frame.shape if frame is not None else (480, 640, 3)
        estado.resultado = {
            "detectado": None,
            "nombre": nombre_estado,
            "frameSize": [int(shape[1]), int(shape[0])],
            "boxes": boxes,
        }


def main() -> None:
    if not HTML_PATH.exists():
        raise FileNotFoundError(f"Falta el archivo de interfaz: {HTML_PATH}")

    print(f"Conectando con Arduino en {PUERTO_ARDUINO} ({BAUDIOS} baud)...")
    try:
        brazo = ControlBrazo(PUERTO_ARDUINO, BAUDIOS)
    except serial.SerialException as exc:
        print(f"No se pudo abrir {PUERTO_ARDUINO}: {exc}")
        print("Verifica que el Arduino esté conectado y que el Monitor Serie de Arduino IDE esté cerrado.")
        return
    print("Arduino conectado en reposo (HOME).")

    ips = obtener_ips_locales()
    urls = [f"https://{ip}:{PUERTO}" for ip in ips]
    cert_file, key_file = asegurar_certificado(ips)

    estado = EstadoCamara()
    listo = iniciar_servidor(estado, cert_file, key_file)
    listo.wait(timeout=5)

    print("=" * 60)
    print("Mapa activo: Cubos IZQUIERDA (3 zonas) -> Recipientes DERECHA (Y/B/R)")
    print("Abre en Safari del iPhone:")
    for url in urls:
        print(" ->", url)
    print("Teclas: [p] Pausar  [h] HSV zonas  [q] Salir")
    print("=" * 60)

    candidato: tuple[int, str] | None = None
    contador = 0
    pausa = False
    enfriamiento_hasta = 0.0
    brazo_estaba_ocupado = False
    alguna_clasificacion = False
    ventana = "Clasificador Cubos (iPhone -> Brazo)"

    try:
        while True:
            frame, activo = estado.obtener_frame()
            ocupado, zona_activa, color_activo = brazo.estado_activo()

            if brazo_estaba_ocupado and not ocupado:
                # Espera breve tras regresar a HOME para que no lea frames residuales del brazo
                enfriamiento_hasta = time.time() + 0.7
                candidato = None
                contador = 0
            brazo_estaba_ocupado = ocupado

            if frame is None or not activo:
                vista = pantalla_espera(urls)
                cv2.putText(vista, f"Arduino en reposo ({PUERTO_ARDUINO})", (25, 390),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.58, (120, 255, 180), 1)
                cv2.imshow(ventana, vista)
            else:
                zonas_px = [rect_px(z, frame.shape) for z in ZONAS_INICIO_NORM]
                bins_px = {cod: rect_px(RECIPIENTES_NORM[cod], frame.shape) for cod in COLORES_CUBO}

                detectados: list[tuple[str | None, float]] = []
                for x, y, w, h in zonas_px:
                    detectados.append(detectar_color_cubo(frame[y:y + h, x:x + w]))

                primero_disponible: tuple[int, str, float] | None = None
                for idx, (cod, pct) in enumerate(detectados):
                    if cod is not None:
                        primero_disponible = (idx, cod, pct)
                        break

                if not pausa and not ocupado and time.time() >= enfriamiento_hasta:
                    if primero_disponible is None:
                        candidato = None
                        contador = 0
                    else:
                        idx_d, cod_d, pct_d = primero_disponible
                        actual = (idx_d, cod_d)
                        if actual == candidato:
                            contador += 1
                        else:
                            candidato = actual
                            contador = 1

                        if contador >= FRAMES_ESTABLE:
                            nombre_c = COLORES[cod_d]["nombre"]
                            print(f"Cubo {nombre_c} en Zona {idx_d + 1} ({pct_d:.0%}) -> MOVE:{idx_d}:{cod_d}")
                            brazo.enviar_move(idx_d, cod_d)
                            alguna_clasificacion = True
                            ocupado = True
                            zona_activa = idx_d
                            color_activo = cod_d
                            candidato = None
                            contador = 0

                if ocupado and zona_activa is not None and color_activo is not None:
                    nombre_estado = f"Moviendo Cubo {zona_activa + 1} ({COLORES[color_activo]['nombre']})"
                elif primero_disponible is not None:
                    idx_d, cod_d, _ = primero_disponible
                    nombre_estado = f"Cubo {idx_d + 1}: {COLORES[cod_d]['nombre']} ({contador}/{FRAMES_ESTABLE})"
                elif alguna_clasificacion:
                    nombre_estado = "Clasificacion completa - En reposo (HOME)"
                else:
                    nombre_estado = "En reposo (HOME) - Sin cubos"

                if pausa:
                    nombre_estado += " [PAUSA]"

                actualizar_overlay_iphone(estado, nombre_estado, zonas_px, detectados, bins_px, zona_activa)

                vista = frame.copy()

                # Dibujar 3 zonas de cubos (IZQUIERDA)
                for idx, (x, y, w, h) in enumerate(zonas_px):
                    cod, pct = detectados[idx]
                    col = COLORES[cod]["bgr"] if cod else (180, 180, 180)
                    grosor = 3 if idx == zona_activa else 2
                    cv2.rectangle(vista, (x, y), (x + w, y + h), col, grosor)
                    etiqueta = f"Z{idx + 1}: {COLORES[cod]['nombre']} ({pct:.0%})" if cod else f"Z{idx + 1}: Vacio"
                    cv2.putText(vista, etiqueta, (x, max(20, y - 6)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 2)

                # Dibujar 3 recipientes (DERECHA)
                for cod in COLORES_CUBO:
                    bx, by, bw, bh = bins_px[cod]
                    col = COLORES[cod]["bgr"]
                    grosor = 3 if cod == color_activo else 2
                    cv2.rectangle(vista, (bx, by), (bx + bw, by + bh), col, grosor)
                    cv2.putText(vista, f"Recip. {COLORES[cod]['nombre']}", (bx, max(20, by - 6)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 2)

                # Flecha visual desde la zona activa al recipiente destino mientras el brazo se mueve
                if ocupado and zona_activa is not None and color_activo is not None:
                    sx, sy, sw, sh = zonas_px[zona_activa]
                    dx, dy, dw, dh = bins_px[color_activo]
                    cv2.arrowedLine(
                        vista,
                        (sx + sw, sy + sh // 2),
                        (dx, dy + dh // 2),
                        COLORES[color_activo]["bgr"],
                        3,
                        tipLength=0.04,
                    )

                cv2.putText(vista, nombre_estado, (12, 26),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2)

                totales = brazo.obtener_totales()
                resumen = "  ".join(f"{COLORES[k]['nombre']}:{v}" for k, v in totales.items())
                cv2.putText(vista, resumen, (12, vista.shape[0] - 12),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)

                cv2.imshow(ventana, vista)

            tecla = cv2.waitKey(20) & 0xFF
            if tecla == ord("q"):
                break
            elif tecla == ord("p"):
                pausa = not pausa
            elif tecla == ord("h") and frame is not None and activo:
                for idx, (x, y, w, h) in enumerate(rect_px(z, frame.shape) for z in ZONAS_INICIO_NORM):
                    roi = frame[y:y + h, x:x + w]
                    prom = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV).reshape(-1, 3).mean(axis=0).astype(int)
                    print(f"Zona {idx + 1} HSV promedio: H={prom[0]} S={prom[1]} V={prom[2]}")
    finally:
        cv2.destroyAllWindows()
        brazo.cerrar()


if __name__ == "__main__":
    main()
