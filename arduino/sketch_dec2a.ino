const int LED_PIN    = 7;   // D7 (S) -> Resistor -> Green LED (+)
const int BUZZER_PIN = 8;   // D8 (S) -> Buzzer Red wire (+)
const int BOARD_LED  = 13;  // Built-in L LED on Nano

void setup() {
  Serial.begin(9600);
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(BOARD_LED, OUTPUT);

  digitalWrite(LED_PIN, LOW);
  digitalWrite(BUZZER_PIN, LOW);
  digitalWrite(BOARD_LED, LOW);
}

void loop() {
  if (Serial.available() > 0) {
    char cmd = Serial.read();
    if (cmd == '1') {
      digitalWrite(LED_PIN, HIGH);
      digitalWrite(BUZZER_PIN, HIGH);
      digitalWrite(BOARD_LED, HIGH);
    } else if (cmd == '0') {
      digitalWrite(LED_PIN, LOW);
      digitalWrite(BUZZER_PIN, LOW);
      digitalWrite(BOARD_LED, LOW);
    }
  }
}