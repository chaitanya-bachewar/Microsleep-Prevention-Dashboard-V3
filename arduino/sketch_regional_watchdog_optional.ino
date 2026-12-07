// Microsleep Prevention Dashboard - Arduino alert controller
// Compatible with the existing Python serial commands:
// '1' = prolonged eye-closure alert
// '0' = normal / uncertain / face not visible (alarm OFF)
//
// Pin assignments retained from the original sketch:
// D7  -> external alert LED through a suitable resistor
// D8  -> active buzzer module
// D13 -> Arduino onboard LED

const int ALERT_LED_PIN = 7;
const int BUZZER_PIN = 8;
const int BOARD_LED_PIN = 13;

// The Python dashboard sends a heartbeat every 0.5 seconds.
// If communication stops, this watchdog turns the alarm OFF.
const unsigned long SERIAL_FAILSAFE_MS = 1800;
unsigned long lastCommandTime = 0;
bool alarmActive = false;

void setAlarm(bool enabled) {
  alarmActive = enabled;
  digitalWrite(ALERT_LED_PIN, enabled ? HIGH : LOW);
  digitalWrite(BUZZER_PIN, enabled ? HIGH : LOW);
  digitalWrite(BOARD_LED_PIN, enabled ? HIGH : LOW);
}

void setup() {
  Serial.begin(9600);
  pinMode(ALERT_LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(BOARD_LED_PIN, OUTPUT);

  setAlarm(false);
  lastCommandTime = millis();
}

void loop() {
  while (Serial.available() > 0) {
    char command = Serial.read();
    if (command == '1') {
      setAlarm(true);
      lastCommandTime = millis();
    } else if (command == '0') {
      setAlarm(false);
      lastCommandTime = millis();
    }
  }

  // Fail-safe: never leave the buzzer latched ON after software/USB failure.
  if (alarmActive && (millis() - lastCommandTime > SERIAL_FAILSAFE_MS)) {
    setAlarm(false);
  }
}
