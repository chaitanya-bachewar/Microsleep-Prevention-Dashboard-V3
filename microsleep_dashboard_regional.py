"""Microsleep Prevention Dashboard - regional exhibition build.

Designed for:
- Python 3.12 virtual environment
- MediaPipe 0.10.21 legacy Face Mesh API
- OpenCV, NumPy, pyserial
- Existing Arduino serial protocol: b'1' = alert, b'0' = safe/off

This is an educational prototype, not a certified driver-safety device.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Optional

import cv2
import mediapipe as mp
import numpy as np
import serial
import serial.tools.list_ports


# --------------------------- USER CONFIGURATION --------------------------- #

# Your previous project used camera index 1, so try it first. If unavailable,
# the script tries 0 and 2 automatically.
CAMERA_INDEXES = (1, 0, 2)
CAMERA_WIDTH = 1280
CAMERA_HEIGHT = 720
CAMERA_FPS = 30

SERIAL_BAUD = 9600
SERIAL_PORT_OVERRIDE: Optional[str] = None  # Example: "COM6"; None = auto-detect

DEFAULT_EAR_THRESHOLD = 0.21
CLOSED_EYE_SECONDS = 1.5
EAR_SMOOTHING_FRAMES = 5

# If the face occupies less than this fraction of the frame width, the system
# asks the person to move closer instead of making an unreliable decision.
MIN_FACE_WIDTH_RATIO = 0.12

# The left/right EARs should broadly agree. A large mismatch can indicate
# head angle, glare, or partial obstruction; it must not trigger an alarm.
MAX_EAR_DIFFERENCE = 0.14

# A C-key calibration collects open-eye samples for this many seconds.
CALIBRATION_SECONDS = 2.5
CALIBRATION_MIN_SAMPLES = 18
CALIBRATION_EAR_MIN = 0.16
CALIBRATION_EAR_MAX = 0.60
CALIBRATION_RATIO = 0.72
CALIBRATED_THRESHOLD_MIN = 0.16
CALIBRATED_THRESHOLD_MAX = 0.25

# Mild contrast enhancement for landmark detection. This can help under
# moderately poor lighting, but cannot restore detail lost in very dark video.
GAMMA_CORRECTION = 1.15
CLAHE_CLIP_LIMIT = 1.8

# Send a periodic serial heartbeat so the optional Arduino watchdog can detect
# a stalled Python process. The existing 0/1 sketch also accepts these messages.
ARDUINO_HEARTBEAT_SECONDS = 0.50

WINDOW_NAME = "Microsleep Prevention Dashboard | Q = Quit, C = Calibrate"


# MediaPipe Face Mesh eye landmarks (six points per eye).
LEFT_EYE = [362, 385, 387, 263, 373, 380]
RIGHT_EYE = [33, 160, 158, 133, 153, 144]


# ------------------------------- UTILITIES -------------------------------- #

def log(message: str) -> None:
    print(message, flush=True)


def connect_arduino() -> Optional[serial.Serial]:
    """Find the Arduino-compatible serial port. Continue in visual-only mode
    if it is disconnected, so the camera/software can still be checked.
    """
    ports = list(serial.tools.list_ports.comports())

    if SERIAL_PORT_OVERRIDE:
        candidates = [p for p in ports if p.device.upper() == SERIAL_PORT_OVERRIDE.upper()]
    else:
        candidates = [
            p for p in ports
            if any(token in (p.description or "").upper()
                   for token in ("CH340", "USB-SERIAL", "ARDUINO", "USB UART"))
        ]

    for port in candidates:
        try:
            connection = serial.Serial(port.device, SERIAL_BAUD, timeout=0.2)
            time.sleep(2.0)  # Allow common Arduino boards to reset after serial open.
            log(f"[OK] Connected to Arduino on {port.device}")
            return connection
        except serial.SerialException as exc:
            log(f"[WARNING] Could not open {port.device}: {exc}")

    log("[WARNING] Arduino not found. Running visual detection only.")
    if ports:
        log("[INFO] Detected serial ports: " + ", ".join(f"{p.device} ({p.description})" for p in ports))
    else:
        log("[INFO] No serial ports detected.")
    return None


def open_camera() -> tuple[cv2.VideoCapture, int]:
    """Open the first available camera using DirectShow on Windows."""
    for index in CAMERA_INDEXES:
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if cap.isOpened():
            # Requests only: drivers may ignore unsupported resolutions/FPS.
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
            cap.set(cv2.CAP_PROP_FPS, CAMERA_FPS)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

            # Warm up the camera and discard stale initial frames.
            ok = False
            frame = None
            for _ in range(12):
                ok, frame = cap.read()
                if ok and frame is not None:
                    break
                time.sleep(0.05)

            if ok and frame is not None:
                actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                actual_fps = cap.get(cv2.CAP_PROP_FPS)
                log(f"[OK] Camera opened at index {index}: {actual_w}x{actual_h}, requested {CAMERA_FPS} FPS (reported {actual_fps:.1f})")
                if actual_w < 1280:
                    log("[WARNING] Camera did not provide 1280px width. Face-distance performance may be reduced.")
                return cap, index

        cap.release()

    raise RuntimeError(
        "No webcam could be opened. Close Camera/Teams/Zoom apps and check the webcam connection."
    )


def enhance_for_detection(frame: np.ndarray, clahe: cv2.CLAHE, gamma_lut: np.ndarray) -> np.ndarray:
    """Apply mild gamma and local contrast enhancement for landmark detection."""
    gamma_frame = cv2.LUT(frame, gamma_lut)
    lab = cv2.cvtColor(gamma_frame, cv2.COLOR_BGR2LAB)
    lightness, a_channel, b_channel = cv2.split(lab)
    lightness = clahe.apply(lightness)
    enhanced_lab = cv2.merge((lightness, a_channel, b_channel))
    return cv2.cvtColor(enhanced_lab, cv2.COLOR_LAB2BGR)


def eye_aspect_ratio(points: list[tuple[float, float]], indices: list[int]) -> float:
    """Calculate EAR from six eye landmark coordinates."""
    p = [np.asarray(points[index], dtype=np.float32) for index in indices]
    vertical_1 = np.linalg.norm(p[1] - p[5])
    vertical_2 = np.linalg.norm(p[2] - p[4])
    horizontal = np.linalg.norm(p[0] - p[3])
    if horizontal < 1e-5:
        return 0.0
    return float((vertical_1 + vertical_2) / (2.0 * horizontal))


def send_arduino_state(
    arduino: Optional[serial.Serial],
    alert: bool,
    state: dict,
    force: bool = False,
) -> None:
    """Send 1 for drowsiness and 0 for all non-alarm/unknown states."""
    if arduino is None or not arduino.is_open:
        return

    command = b"1" if alert else b"0"
    now = time.monotonic()
    changed = command != state["last_command"]
    heartbeat_due = (now - state["last_send_time"]) >= ARDUINO_HEARTBEAT_SECONDS

    if force or changed or heartbeat_due:
        try:
            arduino.write(command)
            state["last_command"] = command
            state["last_send_time"] = now
        except serial.SerialException as exc:
            log(f"[ERROR] Arduino serial communication failed: {exc}")


def draw_eye_points(frame: np.ndarray, points: list[tuple[float, float]], indices: list[int]) -> None:
    eye_points = np.asarray([points[i] for i in indices], dtype=np.int32)
    cv2.polylines(frame, [eye_points], isClosed=True, color=(255, 220, 0), thickness=2)
    for x, y in eye_points:
        cv2.circle(frame, (int(x), int(y)), 2, (0, 255, 255), -1)


def draw_text(
    frame: np.ndarray,
    text: str,
    position: tuple[int, int],
    color: tuple[int, int, int],
    scale: float = 0.65,
    thickness: int = 2,
) -> None:
    cv2.putText(frame, text, position, cv2.FONT_HERSHEY_SIMPLEX,
                scale, color, thickness, cv2.LINE_AA)


def calibrate_thresholds(
    left_samples: list[float], right_samples: list[float],
    current_left: float, current_right: float,
) -> tuple[float, float, bool]:
    """Derive conservative per-eye thresholds from open-eye calibration samples."""
    if len(left_samples) < CALIBRATION_MIN_SAMPLES or len(right_samples) < CALIBRATION_MIN_SAMPLES:
        return current_left, current_right, False

    left_baseline = float(np.median(left_samples))
    right_baseline = float(np.median(right_samples))
    left_threshold = float(np.clip(left_baseline * CALIBRATION_RATIO,
                                   CALIBRATED_THRESHOLD_MIN, CALIBRATED_THRESHOLD_MAX))
    right_threshold = float(np.clip(right_baseline * CALIBRATION_RATIO,
                                    CALIBRATED_THRESHOLD_MIN, CALIBRATED_THRESHOLD_MAX))
    return left_threshold, right_threshold, True


# --------------------------------- MAIN ------------------------------------ #

def main() -> int:
    # Fail clearly instead of silently falling back to the less reliable Haar detector.
    if not hasattr(mp, "solutions"):
        raise RuntimeError(
            f"MediaPipe {getattr(mp, '__version__', 'unknown')} does not expose mp.solutions. "
            "Run this script using the project's Python 3.12 .venv with mediapipe==0.10.21."
        )

    arduino = connect_arduino()
    try:
        cap, camera_index = open_camera()
    except Exception:
        if arduino is not None:
            arduino.close()
        raise

    face_mesh = mp.solutions.face_mesh.FaceMesh(
        static_image_mode=False,
        max_num_faces=1,
        refine_landmarks=True,
        min_detection_confidence=0.50,
        min_tracking_confidence=0.50,
    )

    clahe = cv2.createCLAHE(clipLimit=CLAHE_CLIP_LIMIT, tileGridSize=(8, 8))
    gamma_lut = np.array(
        [min(255, int(((i / 255.0) ** (1.0 / GAMMA_CORRECTION)) * 255.0)) for i in range(256)],
        dtype=np.uint8,
    )

    left_ear_history: deque[float] = deque(maxlen=EAR_SMOOTHING_FRAMES)
    right_ear_history: deque[float] = deque(maxlen=EAR_SMOOTHING_FRAMES)
    left_threshold = DEFAULT_EAR_THRESHOLD
    right_threshold = DEFAULT_EAR_THRESHOLD
    closed_since: Optional[float] = None
    serial_state = {"last_command": None, "last_send_time": 0.0}

    calibration_active = False
    calibration_started = 0.0
    calibration_left: list[float] = []
    calibration_right: list[float] = []
    calibration_message = "Press C to calibrate with eyes open"

    fps_counter = 0
    fps_started = time.monotonic()
    displayed_fps = 0.0

    log("[OK] Using MediaPipe Face Mesh AI")
    log("[INFO] Press C in the camera window with eyes open to calibrate.")
    log("[INFO] Press Q in the camera window to quit.")

    try:
        send_arduino_state(arduino, False, serial_state, force=True)

        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                send_arduino_state(arduino, False, serial_state, force=True)
                log("[ERROR] Camera frame could not be read.")
                break

            frame = cv2.flip(frame, 1)
            height, width = frame.shape[:2]
            detection_frame = enhance_for_detection(frame, clahe, gamma_lut)
            rgb = cv2.cvtColor(detection_frame, cv2.COLOR_BGR2RGB)
            result = face_mesh.process(rgb)
            # Show the same mildly enhanced image used by Face Mesh so the
            # operator can judge whether lighting and facial detail are adequate.
            frame = detection_frame.copy()

            status = "FACE NOT DETECTED"
            status_color = (150, 150, 150)
            alarm = False
            left_ear = None
            right_ear = None
            avg_left = None
            avg_right = None
            closed_duration = 0.0
            face_width_ratio = 0.0

            if result.multi_face_landmarks:
                landmarks = result.multi_face_landmarks[0].landmark
                coords = [(float(p.x * width), float(p.y * height)) for p in landmarks]

                min_x = max(0, int(min(p[0] for p in coords)))
                max_x = min(width - 1, int(max(p[0] for p in coords)))
                min_y = max(0, int(min(p[1] for p in coords)))
                max_y = min(height - 1, int(max(p[1] for p in coords)))
                face_width = max(0, max_x - min_x)
                face_width_ratio = face_width / float(width)

                if face_width > 0 and max_y > min_y:
                    cv2.rectangle(frame, (min_x, min_y), (max_x, max_y), (255, 190, 0), 2)

                if face_width_ratio < MIN_FACE_WIDTH_RATIO:
                    status = "MOVE CLOSER - FACE TOO SMALL"
                    status_color = (0, 180, 255)
                    closed_since = None
                    left_ear_history.clear()
                    right_ear_history.clear()
                else:
                    left_ear = eye_aspect_ratio(coords, LEFT_EYE)
                    right_ear = eye_aspect_ratio(coords, RIGHT_EYE)

                    # Closed eyes can legitimately produce EAR values below 0.16
                    # (your earlier test showed about 0.13), so do not reject them.
                    valid_ears = (
                        0.02 <= left_ear <= 0.70
                        and 0.02 <= right_ear <= 0.70
                    )

                    if valid_ears:
                        left_ear_history.append(left_ear)
                        right_ear_history.append(right_ear)
                        avg_left = float(np.median(left_ear_history))
                        avg_right = float(np.median(right_ear_history))

                        draw_eye_points(frame, coords, LEFT_EYE)
                        draw_eye_points(frame, coords, RIGHT_EYE)

                        # Calibration is deliberately user-triggered. The operator
                        # must look at the camera with both eyes comfortably open.
                        if calibration_active:
                            # Only collect samples that look like open eyes.
                            if (CALIBRATION_EAR_MIN <= avg_left <= CALIBRATION_EAR_MAX
                                    and CALIBRATION_EAR_MIN <= avg_right <= CALIBRATION_EAR_MAX):
                                calibration_left.append(avg_left)
                                calibration_right.append(avg_right)
                            status = "CALIBRATING - KEEP EYES OPEN"
                            status_color = (255, 200, 0)
                            closed_since = None

                        elif abs(avg_left - avg_right) > MAX_EAR_DIFFERENCE:
                            status = "CHECK CAMERA VIEW / EYE VISIBILITY"
                            status_color = (0, 180, 255)
                            closed_since = None

                        else:
                            left_closed = avg_left < left_threshold
                            right_closed = avg_right < right_threshold

                            if left_closed and right_closed:
                                if closed_since is None:
                                    closed_since = time.monotonic()
                                closed_duration = time.monotonic() - closed_since

                                if closed_duration >= CLOSED_EYE_SECONDS:
                                    status = "DROWSINESS ALERT"
                                    status_color = (0, 0, 255)
                                    alarm = True
                                else:
                                    status = "EYES CLOSED - CHECKING"
                                    status_color = (0, 180, 255)
                            elif left_closed != right_closed:
                                status = "EYE SIGNAL UNCERTAIN"
                                status_color = (0, 180, 255)
                                closed_since = None
                            else:
                                status = "NORMAL - EYES OPEN"
                                status_color = (0, 220, 0)
                                closed_since = None
                    else:
                        status = "EYE LANDMARKS UNCERTAIN"
                        status_color = (0, 180, 255)
                        closed_since = None
                        left_ear_history.clear()
                        right_ear_history.clear()

            else:
                closed_since = None
                left_ear_history.clear()
                right_ear_history.clear()

            if calibration_active and time.monotonic() - calibration_started >= CALIBRATION_SECONDS:
                left_threshold, right_threshold, success = calibrate_thresholds(
                    calibration_left, calibration_right, left_threshold, right_threshold
                )
                calibration_active = False
                calibration_message = (
                    f"Calibration OK: L {left_threshold:.2f} / R {right_threshold:.2f}"
                    if success else
                    "Calibration incomplete - face/eyes not stable; retry C"
                )
                log("[OK] " + calibration_message if success else "[WARNING] " + calibration_message)

            # Only a verified prolonged closure activates the Arduino. Unknown,
            # obstructed, too-far or face-missing states always keep the alarm off.
            send_arduino_state(arduino, alarm, serial_state)

            # FPS estimate for the display.
            fps_counter += 1
            now = time.monotonic()
            if now - fps_started >= 1.0:
                displayed_fps = fps_counter / (now - fps_started)
                fps_counter = 0
                fps_started = now

            # Dashboard overlay.
            cv2.rectangle(frame, (0, 0), (width, 155), (20, 25, 32), -1)
            draw_text(frame, "MICROSLEEP PREVENTION DASHBOARD", (20, 32), (255, 255, 255), 0.72, 2)
            draw_text(frame, status, (20, 76), status_color, 0.82, 2)

            left_text = f"LEFT EAR: {avg_left:.2f}" if avg_left is not None else "LEFT EAR: --"
            right_text = f"RIGHT EAR: {avg_right:.2f}" if avg_right is not None else "RIGHT EAR: --"
            draw_text(frame, left_text, (20, 112), (255, 230, 0), 0.58, 2)
            draw_text(frame, right_text, (235, 112), (255, 230, 0), 0.58, 2)

            if closed_since is not None:
                timer_text = f"CLOSURE: {closed_duration:.1f}s / {CLOSED_EYE_SECONDS:.1f}s"
            else:
                timer_text = f"CLOSURE: 0.0s / {CLOSED_EYE_SECONDS:.1f}s"
            draw_text(frame, timer_text, (20, 143), (235, 235, 235), 0.52, 1)

            if arduino is None:
                connection_text = "ARDUINO: NOT CONNECTED"
                connection_color = (0, 180, 255)
            else:
                connection_text = "ARDUINO: CONNECTED"
                connection_color = (0, 220, 0)
            draw_text(frame, connection_text, (width - 330, 32), connection_color, 0.52, 2)
            draw_text(frame, f"CAM: {width}x{height}  FPS: {displayed_fps:.1f}",
                      (width - 330, 61), (220, 220, 220), 0.48, 1)
            draw_text(frame, f"EAR LIMIT L/R: {left_threshold:.2f}/{right_threshold:.2f}",
                      (width - 330, 88), (220, 220, 220), 0.45, 1)
            draw_text(frame, "C: CALIBRATE (EYES OPEN)   Q: QUIT", (20, height - 18),
                      (255, 255, 255), 0.48, 1)

            # Keep the calibration note in the console and display it briefly in
            # the footer area when it changes; avoid covering the live status.
            cv2.imshow(WINDOW_NAME, frame)

            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if key == ord("c") and not calibration_active:
                calibration_active = True
                calibration_started = time.monotonic()
                calibration_left.clear()
                calibration_right.clear()
                closed_since = None
                calibration_message = "Calibration started"
                log("[INFO] Calibration started. Look straight at the camera with both eyes open.")

    finally:
        # Always silence the alarm before releasing hardware.
        send_arduino_state(arduino, False, serial_state, force=True)
        if arduino is not None:
            try:
                arduino.close()
            except serial.SerialException:
                pass
        cap.release()
        face_mesh.close()
        cv2.destroyAllWindows()
        log("[INFO] Dashboard stopped safely.")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        log("\n[INFO] Stopped by user.")
        raise SystemExit(0)
    except Exception as exc:
        log(f"[FATAL] {exc}")
        raise SystemExit(1)
