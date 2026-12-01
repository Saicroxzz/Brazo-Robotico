# Clasificador Automático de Cubos por Color con Brazo Robótico y Cámara iPhone

Proyecto de robótica y visión por computadora que detecta cubos de colores (**Amarillo**, **Azul** y **Rojo**) mediante la cámara de un **iPhone** (sin instalar apps adicionales, directo desde **Safari**) y controla automáticamente un **brazo robótico de 4 servos** conectado a un **Arduino UNO** para recoger cada cubo y depositarlo en el recipiente de su mismo color.

---

## ¿De qué trata y cuál es el mapa de trabajo?

La cámara divide el área de trabajo en dos lados:

- **Izquierda — 3 zonas de inicio (`Z1` Arriba, `Z2` Medio, `Z3` Abajo):** donde se colocan los cubos por clasificar. La cámara detecta **en qué zona** está cada cubo y **qué color** tiene (puede ir cualquier color en cualquiera de las 3 posiciones).
- **Derecha — 3 recipientes de destino:**
  - **Arriba:** Amarillo (`Y`)
  - **Medio:** Azul (`B`)
  - **Abajo:** Rojo (`R`)

Cuando el sistema detecta cubos en las zonas de inicio durante `15` fotogramas estables, envía la orden al brazo, recoge los cubos uno por uno, los deposita en el recipiente del mismo color y regresa automáticamente a la posición de reposo (`HOME`), quedando detenido cuando no quedan cubos.

---

## Cómo funciona (Arquitectura)

```mermaid
flowchart LR
    A["iPhone Safari\n(interfaz_camara.html)"] -- "JPEG por WebSocket (wss://:8443)" --> B["PC Python\n(clasificador_iphone.py)"]
    B -- "Overlay 6 recuadros + estado (JSON)" --> A
    B -- "Detección HSV en 3 zonas (OpenCV)" --> C{"¿Color estable\n15 frames?"}
    C -- "Sí: MOVE:zona:color" --> D["Arduino UNO (COM5, 9600 baud)\n(mov_robot.ino)"]
    D -- "Mueve servos MG90S (D3,D5,D6,D9)" --> E["Recoge cubo y lo lleva al recipiente"]
    E -- "Vuelve a HOME y responde DONE" --> B
```

1. **Captura sin app en el iPhone ([interfaz_camara.html](interfaz_camara.html)):**
   - iOS Safari exige **HTTPS** para habilitar la cámara (`navigator.mediaDevices.getUserMedia`).
   - El servidor Python genera automáticamente un certificado autofirmado en `.certs/` (vía OpenSSL) y expone la interfaz web en `https://<IP_LOCAL>:8443`.
   - Safari envía los fotogramas en JPEG por WebSocket seguro (`wss://`) a la PC y recibe de vuelta los 6 recuadros del mapa y el estado actual.
2. **Visión por computadora ([clasificador_iphone.py](clasificador_iphone.py)):**
   - Convierte cada una de las 3 zonas izquierdas a espacio **HSV** (con desenfoque Gaussiano y operaciones morfológicas en `mascara_color`).
   - Calcula el porcentaje de píxeles que coincide con Amarillo (`Y`), Azul (`B`) o Rojo (`R`) y valida que supere `UMBRAL_AREA` (`12 %`) durante `FRAMES_ESTABLE` (`15` frames seguidos).
   - Envía el comando `MOVE:<zona>:<color>` en un hilo secundario (`ControlBrazo`) para no congelar la vista de video mientras el brazo se mueve.
3. **Control del brazo ([mov_robot.ino](mov_robot.ino)):**
   - Al iniciar envía `"READY"`.
   - Ejecuta la secuencia suave grado a grado (`moverSuave`, cada `18 ms` con límites seguros `15°–165°`):
     `HOME_POSE` → `PICK_ARRIBA[zona]` → `PICK_ABAJO[zona]` → cierra garra → sube → `BIN_ARRIBA[bin]` → `BIN_ABAJO[bin]` → abre garra → sube → `HOME_POSE`.
   - Al terminar responde `"DONE"` para habilitar la detección del siguiente cubo.

---

## Archivos del proyecto

| Archivo | Función |
| :--- | :--- |
| [clasificador_iphone.py](clasificador_iphone.py) | **Programa principal.** Levanta el servidor HTTPS/WebSocket para el iPhone, dibuja el mapa de 3 zonas izquierda + 3 recipientes derecha, clasifica cubos (`Y`, `B`, `R`) y controla el Arduino por `COM5`. |
| [interfaz_camara.html](interfaz_camara.html) | Interfaz web móvil para Safari en iPhone. Captura la cámara trasera/frontal, transmite por WebSocket y superpone los recuadros del mapa. |
| [mov_robot.ino](mov_robot.ino) | Código para **Arduino UNO**. Controla los 4 servos MG90S y procesa comandos por puerto serie (`9600` baudios). |
| [ejecutar_camara_iphone.py](ejecutar_camara_iphone.py) | Utilidad de solo visión (sin Arduino) para probar la cámara del iPhone, generar certificados SSL y revisar los rangos HSV. |
| [probar_camara.py](probar_camara.py) | Módulo base con los rangos `COLORES`, `UMBRAL_AREA` (`0.12`) y `mascara_color()` (orientado originalmente a cámara USB). |
| [clasificador_vision.py](clasificador_vision.py) | Versión original del clasificador para cámara USB (`cv2.VideoCapture`); provee `PUERTO_ARDUINO`, `BAUDIOS`, `FRAMES_ESTABLE` y `esperar_respuesta()`. |

---

## Hardware y protocolo serial

### Conexiones en Arduino UNO + Sensor Shield v5.0
- **Base:** Pin `D3`
- **Hombro:** Pin `D5`
- **Codo:** Pin `D6`
- **Garra:** Pin `D9` (`GARRA_ABIERTA = 60`, `GARRA_CERRADA = 120`)
- **Alimentación recomendada:** fuente externa regulada de **5 V (≥ 2 A)** en el bornero del Sensor Shield v5.0 para evitar caídas de tensión y reinicios del Arduino al mover los 4 servos MG90S.

### Comandos seriales (`9600` baudios, terminados en `\n`)
| Comando | Acción | Respuesta |
| :--- | :--- | :--- |
| `MOVE:<0-2>:<Y\|B\|R>` | Recoge el cubo de la zona izquierda `0`, `1` o `2`, lo deja en el recipiente `Y`/`B`/`R` y vuelve a `HOME`. | `DONE` / `ERR` |
| `PICK:<Y\|B\|R>` | Equivalente a `MOVE:0:<color>`. | `DONE` / `ERR` |
| `HOME` | Lleva el brazo a `{90, 95, 95}` con la garra abierta (`60`). | `DONE` |
| `OFF` | Desacopla los 4 servos (`detach()`). | `DONE` |
| `SB:<ang>` / `SH:<ang>` / `SE:<ang>` / `SG:<ang>` | Modo calibración individual (Base, Hombro, Codo, Garra) limitado entre `15°` y `165°`. | `DONE` / `ERR` |

---

## Requisitos e instalación

En Windows con Python 3:

```powershell
python -m pip install opencv-python numpy aiohttp pyserial
```

*(Nota: para generar el certificado HTTPS de `.certs/` automáticamente se requiere tener `openssl` disponible, incluido por ejemplo en **Git for Windows**).*

---

## Cómo ejecutarlo paso a paso

1. **Calibrar y subir el firmware al Arduino:**
   - Abre [mov_robot.ino](mov_robot.ino) en **Arduino IDE**, ajusta si hace falta `PICK_ARRIBA`, `PICK_ABAJO`, `BIN_ARRIBA` y `BIN_ABAJO` según tu mesa y súbelo al puerto **`COM5`**.
   - Puedes probar ángulos individuales desde el Monitor Serie (`9600` baud) con `SB:90`, `SH:80`, `SE:100`, `SG:60`.
   - **Cierra el Monitor Serie** antes de iniciar Python (para no bloquear `COM5`).
2. **Iniciar el clasificador en la PC:**
   ```powershell
   py C:\Users\wilev\Desktop\mov_robot\clasificador_iphone.py
   ```
3. **Conectar la cámara del iPhone:**
   - Conecta el iPhone a la misma red Wi-Fi (o activa Compartir Internet por USB-C).
   - Abre **Safari** en la dirección `https://<IP>:8443` que muestra la consola (por ejemplo `https://192.168.1.5:8443`).
   - La primera vez acepta el certificado autofirmado: **Mostrar detalles** → **visitar este sitio web**.
   - Coloca el teléfono en **horizontal** y pulsa **Iniciar cámara**.
4. **Atajos de teclado en la ventana de la PC:**
   - `p`: pausar / reanudar la clasificación.
   - `h`: imprimir en consola el valor `HSV` promedio de las 3 zonas izquierdas (útil para calibrar luz).
   - `q`: enviar `HOME` al brazo y cerrar el programa.
