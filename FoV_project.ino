// StudyClimate node: ESP32 + up to 2x SCD41 (CO2, T, RH) -> Mac over BLE.
// SCD41 address is fixed (0x62), so each sensor gets its own I2C bus:
//   lo (1.1 m): Wire  SDA=21 SCL=22
//   hi (2.0 m): Wire1 SDA=32 SCL=33
// Each period sends one JSON line:
//   {"t":ms,"CO2_lo":612,"T_lo":23.41,"RH_lo":45.20,"CO2_hi":...,"T_hi":...,"RH_hi":...}\n
// Missing/failed sensor -> null (keeps columns stable; sensor can be plugged in later).
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLE2902.h>
#include <Wire.h>

// Same firmware on every board. Name = FoV-<n> from this MAC table (sticker the board with n).
// Unknown board falls back to FoV-<last 4 MAC hex>.
const char *MACS[] = {"20:50:0D:F0:D9:6C", "1C:8F:57:39:6E:D0", "B0:3F:D3:64:21:38", "1C:8F:57:39:5E:34"};
#define SVC_UUID "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
#define TX_UUID  "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"
const uint32_t PERIOD_MS = 5000;  // = SCD41 update interval (5 s)
const uint8_t SCD41 = 0x62;
TwoWire *BUS[2] = {&Wire, &Wire1};
const char *SLOT[2] = {"lo", "hi"};

BLECharacteristic *tx;
volatile bool connected = false;

struct Cb : BLEServerCallbacks {
  void onConnect(BLEServer *) override { connected = true; }
  void onDisconnect(BLEServer *) override {
    connected = false;
    BLEDevice::startAdvertising();  // let Mac reconnect
  }
};

// Sensirion CRC-8: poly 0x31, init 0xFF, over 2 data bytes
uint8_t crc8(const uint8_t *p) {
  uint8_t c = 0xFF;
  for (int i = 0; i < 2; i++) {
    c ^= p[i];
    for (int b = 0; b < 8; b++) c = (c & 0x80) ? (c << 1) ^ 0x31 : c << 1;
  }
  return c;
}

bool cmd(TwoWire *w, uint16_t c) {
  w->beginTransmission(SCD41);
  w->write(c >> 8);
  w->write(c & 0xFF);
  return w->endTransmission() == 0;
}

// Reads n 16-bit words (each followed by CRC). false on NACK or CRC error.
bool readWords(TwoWire *w, uint16_t c, uint16_t *out, int n) {
  if (!cmd(w, c)) return false;
  delay(1);
  if (w->requestFrom(SCD41, (uint8_t)(n * 3)) != n * 3) return false;
  for (int i = 0; i < n; i++) {
    uint8_t d[3] = {(uint8_t)w->read(), (uint8_t)w->read(), (uint8_t)w->read()};
    if (crc8(d) != d[2]) return false;
    out[i] = (d[0] << 8) | d[1];
  }
  return true;
}

String readSlot(int i) {
  TwoWire *w = BUS[i];
  uint16_t st, m[3];
  String k = String("_") + SLOT[i];
  // Sensor and loop both tick every 5 s, so a fresh value may be a moment away: wait up to 1.5 s for it.
  bool ok = false;
  for (int n = 0; n < 15 && !ok; n++) {
    if (!readWords(w, 0xE4B8, &st, 1)) break;  // no sensor on this bus
    if (st & 0x07FF) ok = readWords(w, 0xEC05, m, 3);
    else delay(100);
  }
  if (ok) {
    float T = -45 + 175.0f * m[1] / 65535, RH = 100.0f * m[2] / 65535;
    return ",\"CO2" + k + "\":" + m[0] + ",\"T" + k + "\":" + String(T, 2) + ",\"RH" + k + "\":" + String(RH, 2);
  }
  cmd(w, 0x21B1);  // not running (just plugged in / rebooted)? start periodic measurement
  return ",\"CO2" + k + "\":null,\"T" + k + "\":null,\"RH" + k + "\":null";
}

String readSensors() { return readSlot(0) + readSlot(1); }

void setup() {
  Serial.begin(115200);
  Wire.begin(21, 22);
  Wire1.begin(32, 33);
  for (int i = 0; i < 2; i++) cmd(BUS[i], 0x3F86);  // stop (if left running), needs 500 ms
  delay(500);
  for (int i = 0; i < 2; i++) cmd(BUS[i], 0x21B1);  // start periodic measurement

  uint64_t m = ESP.getEfuseMac();
  uint8_t *b = (uint8_t *)&m;
  char mac[18], name[16];
  snprintf(mac, sizeof mac, "%02X:%02X:%02X:%02X:%02X:%02X", b[0], b[1], b[2], b[3], b[4], b[5]);
  snprintf(name, sizeof name, "FoV-%02X%02X", b[4], b[5]);
  for (int i = 0; i < 4; i++)
    if (!strcmp(mac, MACS[i])) snprintf(name, sizeof name, "FoV-%d", i + 1);
  BLEDevice::init(name);
  BLEServer *server = BLEDevice::createServer();
  server->setCallbacks(new Cb());
  BLEService *svc = server->createService(SVC_UUID);
  tx = svc->createCharacteristic(TX_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  tx->addDescriptor(new BLE2902());
  svc->start();
  BLEDevice::getAdvertising()->addServiceUUID(SVC_UUID);
  BLEDevice::startAdvertising();
  Serial.printf("BLE advertising as %s (MAC %s)\n", name, mac);
}

void loop() {
  static uint32_t last = 0;
  if (last && millis() - last < PERIOD_MS) return;
  last = millis() | 1;

  String line = "{\"t\":" + String(last) + readSensors() + "}\n";
  Serial.print(line);  // USB debug copy
  if (!connected) return;
  // ponytail: fixed 20-byte chunks fit the minimum BLE MTU; use getPeerMTU() if throughput matters
  for (size_t i = 0; i < line.length(); i += 20) {
    size_t n = min((size_t)20, line.length() - i);
    tx->setValue((uint8_t *)line.c_str() + i, n);
    tx->notify();
    delay(3);
  }
}
