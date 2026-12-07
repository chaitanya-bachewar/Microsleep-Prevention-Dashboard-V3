# Microsleep Prevention Dashboard

An offline, webcam-based educational prototype that monitors visible eye-closure patterns using MediaPipe Face Mesh and the Eye Aspect Ratio (EAR). When both eyes remain closed beyond the configured duration, Python sends a serial command to an Arduino-compatible board to activate an LED and buzzer.

> **Important:** This is an educational prototype, not a certified driver-safety device or a medical diagnostic system. It detects visual eye-closure patterns; it does not establish that a person is asleep or guarantee detection of every microsleep event.

## Project contents

```text
Microsleep-Prevention-Dashboard-Regional/
├── microsleep_dashboard_regional.py
├── requirements.txt
├── INSTALL.bat
├── RUN_PROJECT.bat
├── .gitignore
├── README.md
└── arduino/
    ├── sketch_dec2a.ino
    └── sketch_regional_watchdog_optional.ino
```

- `microsleep_dashboard_regional.py`: regional Python dashboard.
- `requirements.txt`: pinned Python library versions.
- `INSTALL.bat`: creates `.venv` and installs dependencies.
- `RUN_PROJECT.bat`: launches the dashboard using the project's virtual environment.
- `arduino/sketch_dec2a.ino`: original compatible Arduino sketch used with the `1` / `0` serial commands.
- `arduino/sketch_regional_watchdog_optional.ino`: optional Arduino sketch with a serial timeout fail-safe. It is not required for the standard setup.

## Requirements

- Windows 10 or Windows 11.
- Python 3.12 (64-bit recommended).
- A webcam.
- Arduino Nano-compatible board (optional for visual-only testing).
- USB cable and the LED/buzzer circuit.
- Internet access for the first dependency installation only. Normal camera analysis is performed locally.

This repository does **not** include `.venv`. Python virtual environments are machine-specific and should be recreated on each computer from `requirements.txt`.

## Quick installation (Windows)

1. Download the repository using **Code → Download ZIP**, then extract it.
2. Open the extracted project folder.
3. Install Python 3.12 if it is not already installed. During setup, enable the Python Launcher (`py`) and add Python to PATH.
4. Double-click `INSTALL.bat`.
5. Wait for the dependency installation and import check to complete.
6. Double-click `RUN_PROJECT.bat`.

The first installation requires internet access to download Python packages. After installation, the dashboard's normal processing does not require a cloud service.

## Manual installation commands

Open Command Prompt in the extracted project folder and run these commands one at a time:

```cmd
py -3.12 --version
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -c "import cv2, mediapipe, numpy, serial; print(cv2.__version__, mediapipe.__version__, numpy.__version__, serial.__version__)"
```

To start the dashboard:

```cmd
.venv\Scripts\python.exe microsleep_dashboard_regional.py
```

## Python libraries

The versions below match the project's tested Windows/Python 3.12 environment:

| Package | Version | Purpose |
|---|---:|---|
| `mediapipe` | 0.10.21 | Facial landmark estimation with Face Mesh |
| `opencv-contrib-python` | 4.11.0.86 | Webcam capture and image processing |
| `numpy` | 1.26.4 | Numerical calculations and EAR distances |
| `pyserial` | 3.5 | USB serial communication with Arduino |

Do not install `opencv-python` alongside `opencv-contrib-python` in the same environment. Both provide the `cv2` module and can conflict.

## Arduino setup

1. Open Arduino IDE.
2. Open `arduino/sketch_dec2a.ino`.
3. Select the correct Arduino board and COM port.
4. Upload the sketch.
5. Close Arduino IDE Serial Monitor before starting the Python dashboard.

### Pin mapping

| Arduino pin | Component |
|---|---|
| D7 | External LED (through a suitable resistor) |
| D8 | 5V active buzzer module |
| D13 | Built-in board LED |
| USB serial | Python ↔ Arduino at 9600 baud |

### Serial protocol

| Character | Action |
|---|---|
| `1` | Alert ON |
| `0` | Alert OFF |

The optional watchdog sketch is provided separately. Use it only if you intentionally want the Arduino to turn the alarm off if serial communication stops. The standard sketch is sufficient for the basic tested setup. Do not upload sketches while the Python program or Serial Monitor is using the board.

## Running the dashboard

- Connect the webcam and, if using hardware alerts, the Arduino.
- Close other applications using the webcam.
- Close Arduino Serial Monitor.
- Double-click `RUN_PROJECT.bat`.
- The program tries camera indexes 1, 0, then 2.
- Press `C` in the camera window while looking at the camera with both eyes comfortably open to calibrate (about 2.5 seconds).
- Press `Q` in the camera window to quit.

The default EAR threshold is 0.21 and the configured prolonged-closure duration is 1.5 seconds. Calibration can set separate thresholds for the left and right eyes.

## Camera placement and lighting

- Start with the camera near eye level and approximately 60–90 cm from the subject.
- Keep the face clearly visible and reasonably centred.
- Use moderate, diffuse front lighting.
- Avoid very low lighting and strong backlighting.
- The team's testing observed lower reliability beyond approximately 90 cm and in very low lighting.

The image enhancement in the program may help with moderate underexposure, but it cannot restore detail missing from very dark or blurred frames.

## Troubleshooting

**`py -3.12` is not recognised or Python 3.12 is missing**
- Install Python 3.12 for Windows.
- Ensure the Python Launcher is installed.
- Close and reopen Command Prompt, then run `INSTALL.bat` again.

**`mp.solutions` is missing**
- Make sure you started the project using `RUN_PROJECT.bat`.
- Do not run the script with a different global Python installation.
- Re-run `INSTALL.bat` to restore the pinned dependencies.

**Camera does not open**
- Close Camera, Teams, Zoom, browser camera tabs and other camera applications.
- Reconnect the webcam.
- If necessary, edit `CAMERA_INDEXES` near the top of the Python file.

**Arduino is not detected**
- Check the USB cable and Device Manager COM port.
- Close Arduino Serial Monitor.
- The automatic detection looks for descriptions containing CH340, USB-SERIAL, ARDUINO or USB UART.
- The program can continue in visual-only mode if no Arduino is found.

**Buzzer does not activate**
- Confirm the Arduino sketch is uploaded.
- Check D8, ground and the buzzer module's required supply.
- Confirm that the board uses the expected pin mapping.
- Test the circuit separately before the presentation.

**Detection becomes unreliable**
- Improve front lighting.
- Move the subject closer.
- Keep the webcam near eye level.
- Recalibrate with both eyes open.

## Tested environment and known limits

The project was prepared for Python 3.12 with the dependency versions pinned above. The team reports more than 25 functional test runs covering calibration, normal blinking, prolonged eye closure, face out of frame and Arduino disconnection.

Observed limitations:
- Detection reliability decreases beyond approximately 90 cm in the team's setup.
- Very low lighting reduces performance.
- Camera position, face visibility and image quality influence landmark tracking.

These are functional observations, not a statistically controlled accuracy evaluation. No accuracy percentage or end-to-end latency guarantee is claimed.

## Safety and intended use

This software is a student educational prototype for demonstrating computer vision and embedded electronics. It is not certified for use as a real vehicle safety system. It must not be used to decide whether a driver is safe to continue driving.

## Updating dependencies

The recommended reproducible installation is:

```cmd
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

To inspect installed packages:

```cmd
.venv\Scripts\python.exe -m pip list
```

To save a snapshot of the environment on your own machine (for debugging only):

```cmd
.venv\Scripts\python.exe -m pip freeze > local-freeze.txt
```

Do not replace the curated `requirements.txt` with a random global `pip freeze` output. It can include unrelated packages from your computer.
