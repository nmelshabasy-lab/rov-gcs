/*
  MNFLTY payload controller (Arduino Uno / Nano) - two grippers + two pumps.

  Talks the MNFLTY protocol (see src/gcs/mnflty/protocol.py and PHASE3_GUIDE.md):
    frame = 0xA5 | LEN | TYPE | SEQ | ARGS... | CRC8(LEN..ARGS)      115200 baud

  Wiring (change the pin numbers below to match yours):
    Gripper A servo signal -> D9     Gripper B servo signal -> D10
    Pump A (MOSFET gate)   -> D5     Pump B (MOSFET gate)   -> D6   (both PWM pins)
    Servos and pumps need their own power supply; connect all grounds together.

  Safety: if no valid frame arrives for 2 s (cable cut, GCS crashed) the pumps are switched
  off and the grippers hold their position until a new frame arrives.
*/
#include <Servo.h>

// ---- protocol constants (must match protocol.py) -------------------------------------
const uint8_t SOF = 0xA5;
const uint8_t MAX_BODY = 16;
const uint8_t T_HEARTBEAT = 0x01, T_ACTION = 0x02, T_STATUS_REQ = 0x03, T_STOP_ALL = 0x04;
const uint8_t T_ACK = 0x80, T_NACK = 0x81, T_STATUS = 0x82;
const uint8_t A_OPEN = 0x01, A_CLOSE = 0x02, A_STOP = 0x03, A_SET_POSITION = 0x04;
const uint8_t A_PUMP_ON = 0x10, A_PUMP_OFF = 0x11, A_SET_SPEED = 0x12;
const uint8_t E_BAD_CRC = 0x01, E_BAD_LENGTH = 0x02, E_UNKNOWN_TYPE = 0x03,
              E_UNKNOWN_PAYLOAD = 0x04, E_UNKNOWN_ACTION = 0x05,
              E_WRONG_PAYLOAD_KIND = 0x06, E_BAD_PARAM = 0x07;
const uint8_t FLAG_WATCHDOG = 0x01;
const unsigned long WATCHDOG_MS = 2000;

// ---- hardware settings ---------------------------------------------------------------
const uint8_t GRIP_PINS[2] = {9, 10};
const uint8_t PUMP_PINS[2] = {5, 6};
const uint8_t GRIP_OPEN_DEG = 30;     // tune for your gripper
const uint8_t GRIP_CLOSE_DEG = 150;   // tune for your gripper
const uint8_t GRIP_STEP_DEG = 3;      // servo moves this many degrees per step (smooth motion)
const unsigned long GRIP_STEP_MS = 15;

Servo gripServo[2];
uint8_t gripCurrent[2] = {GRIP_OPEN_DEG, GRIP_OPEN_DEG};
uint8_t gripTarget[2] = {GRIP_OPEN_DEG, GRIP_OPEN_DEG};
uint8_t pumpSpeed[2] = {0, 0};
bool watchdogTripped = false;
unsigned long lastRx = 0;
unsigned long lastStep = 0;

uint8_t rxBuf[3 + MAX_BODY];
uint8_t rxLen = 0;

// ---- function prototypes ---------------------------------------------------------------
uint8_t crc8(const uint8_t *data, uint8_t len);
void sendFrame(uint8_t type, uint8_t seq, const uint8_t *args, uint8_t argLen);
void sendAck(uint8_t seq, uint8_t ackedType);
void sendNack(uint8_t seq, uint8_t ackedType, uint8_t error);
void feedByte(uint8_t b);
void resync();
void handleFrame(uint8_t type, uint8_t seq, const uint8_t *args, uint8_t argLen);
void handleAction(uint8_t seq, const uint8_t *args, uint8_t argLen);
void setPump(uint8_t index, uint8_t speed);
void safeState();
void stepGrippers();

// ---- protocol ------------------------------------------------------------------------
uint8_t crc8(const uint8_t *data, uint8_t len) {
  uint8_t crc = 0;
  for (uint8_t i = 0; i < len; i++) {
    crc ^= data[i];
    for (uint8_t b = 0; b < 8; b++) {
      crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x07) : (uint8_t)(crc << 1);
    }
  }
  return crc;
}

void sendFrame(uint8_t type, uint8_t seq, const uint8_t *args, uint8_t argLen) {
  uint8_t out[3 + MAX_BODY];
  uint8_t len = 2 + argLen;
  out[0] = SOF;
  out[1] = len;
  out[2] = type;
  out[3] = seq;
  for (uint8_t i = 0; i < argLen; i++) out[4 + i] = args[i];
  out[2 + len] = crc8(&out[1], 1 + len);
  Serial.write(out, 3 + len);
}

void sendAck(uint8_t seq, uint8_t ackedType) {
  sendFrame(T_ACK, seq, &ackedType, 1);
}

void sendNack(uint8_t seq, uint8_t ackedType, uint8_t error) {
  uint8_t args[2] = {ackedType, error};
  sendFrame(T_NACK, seq, args, 2);
}

// Byte-by-byte parser; on a bad frame it drops the first byte and re-scans the rest.
void feedByte(uint8_t b) {
  if (rxLen == 0) {
    if (b != SOF) return;
    rxBuf[rxLen++] = b;
    return;
  }
  rxBuf[rxLen++] = b;
  if (rxLen == 2) {
    uint8_t len = rxBuf[1];
    if (len < 2 || len > MAX_BODY) {
      sendNack(0, 0, E_BAD_LENGTH);
      resync();
      return;
    }
  }
  if (rxLen >= 2) {
    uint8_t total = 3 + rxBuf[1];
    if (rxLen == total) {
      if (crc8(&rxBuf[1], total - 2) == rxBuf[total - 1]) {
        uint8_t type = rxBuf[2], seq = rxBuf[3], argLen = rxBuf[1] - 2;
        uint8_t args[MAX_BODY];
        for (uint8_t i = 0; i < argLen; i++) args[i] = rxBuf[4 + i];
        rxLen = 0;
        handleFrame(type, seq, args, argLen);
      } else {
        sendNack(0, 0, E_BAD_CRC);
        resync();
      }
    }
  }
}

void resync() {
  uint8_t tmp[3 + MAX_BODY];
  uint8_t n = rxLen - 1;
  for (uint8_t i = 0; i < n; i++) tmp[i] = rxBuf[1 + i];
  rxLen = 0;
  for (uint8_t i = 0; i < n; i++) feedByte(tmp[i]);
}

void handleFrame(uint8_t type, uint8_t seq, const uint8_t *args, uint8_t argLen) {
  bool wasTripped = watchdogTripped;   // report it once, then resume normal operation
  lastRx = millis();
  watchdogTripped = false;
  if (type == T_HEARTBEAT) {
    if (argLen != 0) sendNack(seq, type, E_BAD_LENGTH); else sendAck(seq, type);
  } else if (type == T_STATUS_REQ) {
    if (argLen != 0) { sendNack(seq, type, E_BAD_LENGTH); return; }
    uint8_t s[5] = {gripCurrent[0], gripCurrent[1], pumpSpeed[0], pumpSpeed[1],
                    (uint8_t)(wasTripped ? FLAG_WATCHDOG : 0)};
    sendFrame(T_STATUS, seq, s, 5);
  } else if (type == T_STOP_ALL) {
    if (argLen != 0) { sendNack(seq, type, E_BAD_LENGTH); return; }
    setPump(0, 0);
    setPump(1, 0);
    gripTarget[0] = gripCurrent[0];
    gripTarget[1] = gripCurrent[1];
    sendAck(seq, type);
  } else if (type == T_ACTION) {
    handleAction(seq, args, argLen);
  } else {
    sendNack(seq, type, E_UNKNOWN_TYPE);
  }
}

void handleAction(uint8_t seq, const uint8_t *args, uint8_t argLen) {
  if (argLen != 3) { sendNack(seq, T_ACTION, E_BAD_LENGTH); return; }
  uint8_t payload = args[0], action = args[1], param = args[2];
  if (payload < 1 || payload > 4) { sendNack(seq, T_ACTION, E_UNKNOWN_PAYLOAD); return; }
  bool known = (action >= A_OPEN && action <= A_SET_POSITION) ||
               (action >= A_PUMP_ON && action <= A_SET_SPEED);
  if (!known) { sendNack(seq, T_ACTION, E_UNKNOWN_ACTION); return; }
  bool isGripper = payload <= 2;
  bool gripperAction = action <= A_SET_POSITION;
  if (isGripper != gripperAction) { sendNack(seq, T_ACTION, E_WRONG_PAYLOAD_KIND); return; }
  if (action == A_SET_POSITION && param > 180) { sendNack(seq, T_ACTION, E_BAD_PARAM); return; }

  uint8_t i = isGripper ? payload - 1 : payload - 3;
  if (action == A_OPEN) gripTarget[i] = GRIP_OPEN_DEG;
  else if (action == A_CLOSE) gripTarget[i] = GRIP_CLOSE_DEG;
  else if (action == A_STOP) gripTarget[i] = gripCurrent[i];
  else if (action == A_SET_POSITION) gripTarget[i] = param;
  else if (action == A_PUMP_ON) setPump(i, 255);
  else if (action == A_PUMP_OFF) setPump(i, 0);
  else if (action == A_SET_SPEED) setPump(i, param);
  sendAck(seq, T_ACTION);
}

// ---- hardware ------------------------------------------------------------------------
void setPump(uint8_t index, uint8_t speed) {
  pumpSpeed[index] = speed;
  analogWrite(PUMP_PINS[index], speed);
}

void safeState() {
  setPump(0, 0);
  setPump(1, 0);
  gripTarget[0] = gripCurrent[0];
  gripTarget[1] = gripCurrent[1];
  watchdogTripped = true;
}

void stepGrippers() {
  if (millis() - lastStep < GRIP_STEP_MS) return;
  lastStep = millis();
  for (uint8_t i = 0; i < 2; i++) {
    if (gripCurrent[i] < gripTarget[i]) {
      gripCurrent[i] = min((uint8_t)(gripCurrent[i] + GRIP_STEP_DEG), gripTarget[i]);
    } else if (gripCurrent[i] > gripTarget[i]) {
      gripCurrent[i] = (gripCurrent[i] - gripTarget[i] > GRIP_STEP_DEG)
                           ? (uint8_t)(gripCurrent[i] - GRIP_STEP_DEG) : gripTarget[i];
    }
    gripServo[i].write(gripCurrent[i]);
  }
}

void setup() {
  Serial.begin(115200);
  for (uint8_t i = 0; i < 2; i++) {
    pinMode(PUMP_PINS[i], OUTPUT);
    analogWrite(PUMP_PINS[i], 0);
    gripServo[i].attach(GRIP_PINS[i]);
    gripServo[i].write(gripCurrent[i]);
  }
  lastRx = millis();
}

void loop() {
  while (Serial.available() > 0) feedByte((uint8_t)Serial.read());
  if (!watchdogTripped && millis() - lastRx > WATCHDOG_MS) safeState();
  stepGrippers();
}
