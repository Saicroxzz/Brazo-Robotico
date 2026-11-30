/*
  Brazo clasificador de cubos de colores (3 zonas inicio -> 3 recipientes)
  Arduino UNO + Sensor Shield v5.0 + 4 servos MG90S
  Base: D3 | Hombro: D5 | Codo: D6 | Garra: D9

  Mapa en la mesa (visto desde la cámara):
    IZQUIERDA (recogida):  0 = Arriba | 1 = Medio | 2 = Abajo
    DERECHA (recipientes): Y = Amarillo (Arriba) | B = Azul (Medio) | R = Rojo (Abajo)

  Comandos por Serial (9600 baud, terminan en salto de línea):
    MOVE:0:R  -> recoge el cubo de la zona izquierda 0 y lo deja en el recipiente ROJO (R)
    MOVE:1:Y  -> recoge de zona 1 y lo deja en AMARILLO (Y)
    MOVE:2:B  -> recoge de zona 2 y lo deja en AZUL (B)
    PICK:R    -> equivalente a MOVE:0:R
    HOME      -> vuelve a posición de reposo
    OFF       -> desacopla los servos (suelta fuerza si está zumbando en pruebas)
    SB:90     -> mueve la base a 90°   (modo calibración)
    SH:90     -> mueve el hombro a 90°
    SE:90     -> mueve el codo a 90°
    SG:90     -> mueve la garra a 90°

  Responde "READY" al iniciar, "DONE" al terminar un comando y "ERR" si hay error.
*/

#include <Servo.h>

// ---------------- PINES ----------------
const uint8_t PIN_BASE   = 3;
const uint8_t PIN_HOMBRO = 5;
const uint8_t PIN_CODO   = 6;
const uint8_t PIN_GARRA  = 9;

Servo sBase, sHombro, sCodo, sGarra;

// ---------------- POSES (¡CALIBRAR SEGÚN TU MESA!) ----------------
struct Pose { int base; int hombro; int codo; };

// Reposo (brazo centrado y despejado de la cámara)
const Pose HOME_POSE = {90, 95, 95};

// 3 zonas de recogida a la IZQUIERDA: [0]=Arriba, [1]=Medio, [2]=Abajo
// (Ángulos seguros iniciales; ajústalos con SB/SH/SE para tu mesa)
const Pose PICK_ARRIBA[3] = {
  {135, 80, 100},  // Zona 0 (Izquierda - Arriba)
  {125, 75, 105},  // Zona 1 (Izquierda - Medio)
  {115, 70, 110}   // Zona 2 (Izquierda - Abajo)
};
const Pose PICK_ABAJO[3] = {
  {135, 55, 125},  // Zona 0 (bajar a agarrar)
  {125, 50, 130},  // Zona 1 (bajar a agarrar)
  {115, 45, 135}   // Zona 2 (bajar a agarrar)
};

// 3 recipientes a la DERECHA: [0]=Amarillo (Y), [1]=Azul (B), [2]=Rojo (R)
const Pose BIN_ARRIBA[3] = {
  {45, 80, 100},   // Recipiente Amarillo (Derecha - Arriba)
  {55, 75, 105},   // Recipiente Azul     (Derecha - Medio)
  {65, 70, 110}    // Recipiente Rojo     (Derecha - Abajo)
};
const Pose BIN_ABAJO[3] = {
  {45, 60, 115},   // Soltar en Amarillo
  {55, 55, 120},   // Soltar en Azul
  {65, 50, 125}    // Soltar en Rojo
};

// Garra (evitar extremos 0°/180° para no forzar el MG90S)
const int GARRA_ABIERTA = 60;
const int GARRA_CERRADA = 120;   // ajustar al tamaño del cubo

// Límites seguros para calibración manual
const int ANG_MIN = 15;
const int ANG_MAX = 165;

// Velocidad: ms por grado (más alto = más lento y suave)
const int VEL_MS = 18;

// Posición actual
int aBase = 90, aHombro = 95, aCodo = 95, aGarra = GARRA_ABIERTA;
bool servosActivos = false;

void asegurarServos() {
  if (servosActivos) return;
  sBase.attach(PIN_BASE);
  sHombro.attach(PIN_HOMBRO);
  sCodo.attach(PIN_CODO);
  sGarra.attach(PIN_GARRA);
  servosActivos = true;
}

void moverSuave(int tBase, int tHombro, int tCodo, int tGarra) {
  asegurarServos();
  tBase   = constrain(tBase,   ANG_MIN, ANG_MAX);
  tHombro = constrain(tHombro, ANG_MIN, ANG_MAX);
  tCodo   = constrain(tCodo,   ANG_MIN, ANG_MAX);
  tGarra  = constrain(tGarra,  ANG_MIN, ANG_MAX);

  while (aBase != tBase || aHombro != tHombro || aCodo != tCodo || aGarra != tGarra) {
    if (aBase   != tBase)   aBase   += (tBase   > aBase)   ? 1 : -1;
    if (aHombro != tHombro) aHombro += (tHombro > aHombro) ? 1 : -1;
    if (aCodo   != tCodo)   aCodo   += (tCodo   > aCodo)   ? 1 : -1;
    if (aGarra  != tGarra)  aGarra  += (tGarra  > aGarra)  ? 1 : -1;
    sBase.write(aBase);
    sHombro.write(aHombro);
    sCodo.write(aCodo);
    sGarra.write(aGarra);
    delay(VEL_MS);
  }
}

void irA(Pose p, int garra) {
  moverSuave(p.base, p.hombro, p.codo, garra);
}

void irHome() {
  irA(HOME_POSE, GARRA_ABIERTA);
}

// ---------------- SECUENCIA PICK & PLACE ----------------
void clasificar(int zonaIdx, int binIdx) {
  irA(HOME_POSE, GARRA_ABIERTA);
  irA(PICK_ARRIBA[zonaIdx], GARRA_ABIERTA);
  irA(PICK_ABAJO[zonaIdx],  GARRA_ABIERTA);
  delay(200);
  irA(PICK_ABAJO[zonaIdx],  GARRA_CERRADA);   // agarra el cubo
  delay(300);
  irA(PICK_ARRIBA[zonaIdx], GARRA_CERRADA);   // levanta el cubo

  // Lleva el cubo al recipiente del mismo color (lado derecho)
  irA(BIN_ARRIBA[binIdx], GARRA_CERRADA);
  irA(BIN_ABAJO[binIdx],  GARRA_CERRADA);
  delay(200);
  irA(BIN_ABAJO[binIdx],  GARRA_ABIERTA);     // suelta en el recipiente
  delay(300);
  irA(BIN_ARRIBA[binIdx], GARRA_ABIERTA);

  // Vuelve a reposo y queda detenido
  irHome();
}

int colorABin(char c) {
  switch (c) {
    case 'Y': return 0; // Amarillo -> Arriba
    case 'B': return 1; // Azul     -> Medio
    case 'R': return 2; // Rojo     -> Abajo
  }
  return -1;
}

// ---------------- SERIAL ----------------
void procesar(String cmd) {
  cmd.trim();
  cmd.toUpperCase();

  // Formato: MOVE:<zona 0-2>:<Y|B|R>
  if (cmd.startsWith("MOVE:") && cmd.length() >= 8 && cmd.charAt(6) == ':') {
    int zonaIdx = cmd.charAt(5) - '0';
    int binIdx  = colorABin(cmd.charAt(7));
    if (zonaIdx < 0 || zonaIdx > 2 || binIdx < 0) {
      Serial.println("ERR");
      return;
    }
    clasificar(zonaIdx, binIdx);
    Serial.println("DONE");
  }
  else if (cmd.startsWith("PICK:") && cmd.length() >= 6) {
    int binIdx = colorABin(cmd.charAt(5));
    if (binIdx < 0) { Serial.println("ERR"); return; }
    clasificar(0, binIdx);
    Serial.println("DONE");
  }
  else if (cmd == "HOME") {
    irHome();
    Serial.println("DONE");
  }
  else if (cmd == "OFF") {
    if (servosActivos) {
      sBase.detach();
      sHombro.detach();
      sCodo.detach();
      sGarra.detach();
      servosActivos = false;
    }
    Serial.println("DONE");
  }
  else if (cmd.startsWith("S") && cmd.indexOf(':') == 2) {
    char servo = cmd.charAt(1);
    int ang = constrain(cmd.substring(3).toInt(), ANG_MIN, ANG_MAX);
    switch (servo) {
      case 'B': moverSuave(ang, aHombro, aCodo, aGarra); break;
      case 'H': moverSuave(aBase, ang, aCodo, aGarra);   break;
      case 'E': moverSuave(aBase, aHombro, ang, aGarra); break;
      case 'G': moverSuave(aBase, aHombro, aCodo, ang);  break;
      default: Serial.println("ERR"); return;
    }
    Serial.println("DONE");
  }
  else {
    Serial.println("ERR");
  }
}

void setup() {
  Serial.begin(9600);
  asegurarServos();

  sBase.write(aBase);
  sHombro.write(aHombro);
  sCodo.write(aCodo);
  sGarra.write(aGarra);
  delay(500);

  irHome();
  Serial.println("READY");
}

void loop() {
  if (Serial.available()) {
    String linea = Serial.readStringUntil('\n');
    if (linea.length() > 0) procesar(linea);
  }
}
