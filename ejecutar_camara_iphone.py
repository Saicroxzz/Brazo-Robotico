"""
Servidor HTTPS/WebSocket + prueba de detección de colores usando la cámara del iPhone
directamente desde Safari (NO necesita instalar apps de cámara en el teléfono).

Requisitos:
  pip install opencv-python numpy aiohttp

Uso:
  1. Ejecuta este archivo:  py ejecutar_camara_iphone.py
  2. Conecta el iPhone a la misma red Wi-Fi que la laptop
     (o activa Compartir Internet por USB-C si no hay Wi-Fi).
  3. Abre en Safari del iPhone la URL https://<IP>:8443 que aparece en pantalla.
     - La primera vez Safari avisará certificado autofirmado:
       pulsa "Mostrar detalles" -> "visitar este sitio web".
  4. Pulsa "Iniciar cámara" en la página y permite el acceso.

Teclas en la ventana de la PC:
  q      -> salir
  h      -> imprime el HSV promedio del recuadro
  m      -> alterna entre ver la cámara y ver las máscaras de cada color
  1-5    -> en modo máscara, elige el color (1=R 2=O 3=Y 4=G 5=B)
"""

import asyncio
import json
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from aiohttp import WSMsgType, web

from probar_camara import CODIGOS, COLORES, ROI, UMBRAL_AREA, mascara_color

PUERTO = 8443
BASE_DIR = Path(__file__).resolve().parent
HTML_PATH = BASE_DIR / "interfaz_camara.html"
CERT_DIR = BASE_DIR / ".certs"
CERT_FILE = CERT_DIR / "cert.pem"
KEY_FILE = CERT_DIR / "key.pem"
IP_MARKER = CERT_DIR / "ips.txt"


def obtener_ips_locales() -> list[str]:
    """Obtiene direcciones IPv4 activas (Wi-Fi / Hotspot USB) excluyendo loopback y APIPA."""
    ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    # Respaldo mediante socket UDP sin envío real de paquetes
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip_primaria = s.getsockname()[0]
        s.close()
        if ip_primaria not in ips and not ip_primaria.startswith("127."):
            ips.insert(0, ip_primaria)
    except OSError:
        pass

    return ips or ["127.0.0.1"]


def buscar_openssl() -> str | None:
    """Busca openssl en PATH o en la instalación estándar de Git for Windows."""
    en_path = shutil.which("openssl")
    if en_path:
        return en_path
    git_openssl = Path(r"C:\Program Files\Git\usr\bin\openssl.exe")
    if git_openssl.exists():
        return str(git_openssl)
    return None


def asegurar_certificado(ips: list[str]) -> tuple[Path, Path]:
    """Genera un certificado HTTPS autofirmado válido para las IPs locales actuales."""
    CERT_DIR.mkdir(exist_ok=True)
    ips_firma = ",".join(sorted(ips))
    if (
        CERT_FILE.exists()
        and KEY_FILE.exists()
        and IP_MARKER.exists()
        and IP_MARKER.read_text(encoding="utf-8").strip() == ips_firma
    ):
        return CERT_FILE, KEY_FILE

    openssl = buscar_openssl()
    san = ",".join(f"IP:{ip}" for ip in ips)

    if openssl:
        cfg_file = CERT_DIR / "openssl.cnf"
        cfg_file.write_text(
            "[req]\n"
            "distinguished_name = dn\n"
            "x509_extensions = v3_req\n"
            "prompt = no\n\n"
            "[dn]\n"
            "CN = camara-iphone.local\n\n"
            "[v3_req]\n"
            "subjectAltName = " + san + "\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                openssl,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-sha256",
                "-days",
                "365",
                "-nodes",
                "-keyout",
                str(KEY_FILE),
                "-out",
                str(CERT_FILE),
                "-config",
                str(cfg_file),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        raise RuntimeError(
            "No se encontró OpenSSL para generar el certificado HTTPS. "
            "Instala Git for Windows o OpenSSL."
        )

    IP_MARKER.write_text(ips_firma, encoding="utf-8")
    return CERT_FILE, KEY_FILE


class EstadoCamara:
    """Estado compartido de forma segura entre el servidor web y la ventana OpenCV."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.frame: np.ndarray | None = None
        self.ultimo_ts: float = 0.0
        self.conectado: bool = False
        self.resultado: dict = {"detectado": None, "nombre": "Sin lápiz", "roi": list(ROI), "frameSize": [640, 480]}

    def actualizar_frame(self, frame: np.ndarray) -> dict:
        with self.lock:
            self.frame = frame
            self.ultimo_ts = time.time()
            self.conectado = True
            return dict(self.resultado)

    def actualizar_resultado(self, detectado: str | None, nombre: str, roi: tuple[int, int, int, int], shape: tuple[int, ...]) -> None:
        with self.lock:
            self.resultado = {
                "detectado": detectado,
                "nombre": nombre,
                "roi": list(roi),
                "frameSize": [int(shape[1]), int(shape[0])],
            }

    def obtener_frame(self) -> tuple[np.ndarray | None, bool]:
        with self.lock:
            if self.frame is None:
                return None, self.conectado
            activo = (time.time() - self.ultimo_ts) < 3.0
            return self.frame.copy(), activo


def ajustar_roi(shape: tuple[int, ...]) -> tuple[int, int, int, int]:
    """Ajusta el ROI al tamaño real del frame para evitar recortes vacíos."""
    alto_f, ancho_f = shape[:2]
    x, y, w, h = ROI
    if x + w <= ancho_f and y + h <= alto_f:
        return x, y, w, h
    w = min(w, max(40, ancho_f // 2))
    h = min(h, max(40, alto_f // 2))
    x = max(0, (ancho_f - w) // 2)
    y = max(0, (alto_f - h) // 2)
    return x, y, w, h


def iniciar_servidor(estado: EstadoCamara, cert_file: Path, key_file: Path) -> threading.Event:
    """Arranca el servidor aiohttp HTTPS/WebSocket en un hilo secundario."""
    listo = threading.Event()

    async def index(_request: web.Request) -> web.Response:
        html = HTML_PATH.read_text(encoding="utf-8")
        return web.Response(
            text=html,
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=4 * 1024 * 1024)
        await ws.prepare(request)
        print("iPhone conectado por WebSocket.")
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    arr = np.frombuffer(msg.data, dtype=np.uint8)
                    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if frame is not None:
                        res = estado.actualizar_frame(frame)
                        await ws.send_str(json.dumps(res))
                elif msg.type == WSMsgType.ERROR:
                    print("Error en WebSocket:", ws.exception())
        finally:
            with estado.lock:
                estado.conectado = False
            print("iPhone desconectado.")
        return ws

    def runner() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        app = web.Application()
        app.router.add_get("/", index)
        app.router.add_get("/ws", ws_handler)

        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))

        async def arrancar() -> None:
            site_runner = web.AppRunner(app)
            await site_runner.setup()
            site = web.TCPSite(site_runner, "0.0.0.0", PUERTO, ssl_context=ssl_ctx)
            await site.start()
            listo.set()
            while True:
                await asyncio.sleep(3600)

        try:
            loop.run_until_complete(arrancar())
        except Exception as exc:
            print("Error iniciando servidor:", exc)
            listo.set()

    hilo = threading.Thread(target=runner, daemon=True)
    hilo.start()
    return listo


def pantalla_espera(urls: list[str]) -> np.ndarray:
    """Genera la imagen informativa mientras no hay video del iPhone."""
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    frame[:] = (30, 22, 15)
    cv2.putText(frame, "Esperando camara del iPhone...", (25, 60),
                cv2.FONT_HERSHEY_SIMPLEX, 0.85, (255, 220, 100), 2)
    cv2.putText(frame, "Abre Safari en tu iPhone y entra a:", (25, 115),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (220, 220, 220), 1)
    for idx, url in enumerate(urls[:3]):
        cv2.putText(frame, url, (25, 160 + idx * 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.85, (80, 255, 140), 2)
    cv2.putText(frame, "1) Acepta el certificado: Mostrar detalles -> Visitar", (25, 310),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (190, 190, 190), 1)
    cv2.putText(frame, "2) Pulsa 'Iniciar camara' y otorga permiso", (25, 345),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (190, 190, 190), 1)
    cv2.putText(frame, "Teclas PC: [m] Mascara  [1-5] Color  [h] HSV  [q] Salir", (25, 430),
                cv2.FONT_HERSHEY_SIMPLEX, 0.52, (150, 180, 220), 1)
    return frame


def main() -> None:
    if not HTML_PATH.exists():
        raise FileNotFoundError(f"Falta el archivo de interfaz: {HTML_PATH}")

    ips = obtener_ips_locales()
    urls = [f"https://{ip}:{PUERTO}" for ip in ips]
    cert_file, key_file = asegurar_certificado(ips)

    estado = EstadoCamara()
    listo = iniciar_servidor(estado, cert_file, key_file)
    listo.wait(timeout=5)

    print("=" * 55)
    print("Interfaz de cámara iPhone lista. Abre en Safari:")
    for url in urls:
        print(" ->", url)
    print("Presiona 'q' en la ventana de OpenCV para salir.")
    print("=" * 55)

    ver_mascara = False
    mascara_abierta = False
    color_mask = 0
    ventana = "Camara iPhone - Prueba de color"

    while True:
        frame, activo = estado.obtener_frame()
        if frame is None or not activo:
            vista = pantalla_espera(urls)
            cv2.imshow(ventana, vista)
        else:
            x, y, w, h = ajustar_roi(frame.shape)
            roi = frame[y:y + h, x:x + w]
            hsv = cv2.cvtColor(cv2.GaussianBlur(roi, (7, 7), 0), cv2.COLOR_BGR2HSV)
            total = hsv.shape[0] * hsv.shape[1]

            porcentajes = {}
            for cod, d in COLORES.items():
                m = mascara_color(hsv, d["rangos"])
                porcentajes[cod] = cv2.countNonZero(m) / total

            mejor = max(porcentajes, key=porcentajes.get)
            detectado = mejor if porcentajes[mejor] >= UMBRAL_AREA else None
            titulo = COLORES[detectado]["nombre"] if detectado else "Sin lapiz"
            estado.actualizar_resultado(detectado, titulo, (x, y, w, h), frame.shape)

            vista = frame.copy()
            col = COLORES[detectado]["bgr"] if detectado else (200, 200, 200)
            cv2.rectangle(vista, (x, y), (x + w, y + h), col, 2)
            cv2.putText(vista, titulo, (x, max(25, y - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.9, col, 2)

            for i, cod in enumerate(CODIGOS):
                p = porcentajes[cod]
                texto = f"{COLORES[cod]['nombre']}: {p:5.1%}"
                cv2.putText(vista, texto, (10, 25 + i * 24), cv2.FONT_HERSHEY_SIMPLEX,
                            0.6, COLORES[cod]["bgr"], 2)
                cv2.rectangle(vista, (150, 12 + i * 24), (150 + int(p * 300), 26 + i * 24),
                              COLORES[cod]["bgr"], -1)

            cv2.imshow(ventana, vista)

            if ver_mascara:
                cod = CODIGOS[color_mask]
                mask_full = mascara_color(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV),
                                          COLORES[cod]["rangos"])
                resultado = cv2.bitwise_and(frame, frame, mask=mask_full)
                cv2.putText(resultado, f"Mascara: {COLORES[cod]['nombre']}", (10, 25),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
                cv2.imshow("Mascara", resultado)
                mascara_abierta = True
            elif mascara_abierta:
                try:
                    cv2.destroyWindow("Mascara")
                except cv2.error:
                    pass
                mascara_abierta = False

        tecla = cv2.waitKey(20) & 0xFF
        if tecla == ord("q"):
            break
        elif tecla == ord("m"):
            ver_mascara = not ver_mascara
        elif ord("1") <= tecla <= ord("5"):
            color_mask = tecla - ord("1")
            ver_mascara = True
        elif tecla == ord("h") and frame is not None and activo:
            x, y, w, h = ajustar_roi(frame.shape)
            roi = frame[y:y + h, x:x + w]
            prom = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV).reshape(-1, 3).mean(axis=0).astype(int)
            print(f"HSV promedio del recuadro: H={prom[0]} S={prom[1]} V={prom[2]}")

    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
