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

WINDOW_NAME = "Microsleep Prevention Dashboard | Dark Blue UI | C = Calibrate | Q = Quit"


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




# --------------------------- DARK BLUE DASHBOARD UI ------------------------ #

UI_WIDTH = 1280
UI_HEIGHT = 720

# OpenCV uses BGR colour order.
UI_BG = (34, 24, 16)             # Deep navy background (#101822 RGB)
UI_PANEL = (52, 35, 25)          # Main panels (#192334 RGB)
UI_CARD = (68, 47, 33)           # Metric cards (#212F44 RGB)
UI_BORDER = (119, 83, 61)        # Subtle blue border
UI_BLUE = (239, 125, 47)         # Bright blue accent
UI_CYAN = (255, 202, 94)         # Cyan-blue highlight
UI_TEXT = (252, 246, 242)        # Main text
UI_MUTED = (205, 178, 160)       # Secondary text
UI_GREEN = (148, 210, 112)       # Normal state
UI_AMBER = (45, 185, 255)        # Warning state
UI_RED = (86, 86, 255)           # Alert state


def ui_text(
    image: np.ndarray,
    text: str,
    x: int,
    y: int,
    color: tuple[int, int, int] = UI_TEXT,
    scale: float = 0.55,
    thickness: int = 1,
    max_width: Optional[int] = None,
) -> None:
    """Draw anti-aliased text, shrinking it when a panel has limited width."""
    scale_value = scale
    if max_width is not None:
        while scale_value > 0.34:
            size = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX,
                                   scale_value, thickness)[0]
            if size[0] <= max_width:
                break
            scale_value -= 0.025
    cv2.putText(
        image, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX,
        scale_value, color, thickness, cv2.LINE_AA
    )


def ui_panel(
    image: np.ndarray,
    x: int,
    y: int,
    width: int,
    height: int,
    fill: tuple[int, int, int] = UI_PANEL,
    border: tuple[int, int, int] = UI_BORDER,
) -> None:
    cv2.rectangle(image, (x, y), (x + width, y + height), fill, -1)
    cv2.rectangle(image, (x, y), (x + width, y + height), border, 1)


def ui_metric_card(
    image: np.ndarray,
    x: int,
    y: int,
    width: int,
    height: int,
    label: str,
    value: str,
    sublabel: str,
    accent: tuple[int, int, int] = UI_CYAN,
) -> None:
    ui_panel(image, x, y, width, height, UI_CARD)
    cv2.rectangle(image, (x, y), (x + 4, y + height), accent, -1)
    ui_text(image, label, x + 15, y + 25, UI_MUTED, 0.39, 1, width - 28)
    ui_text(image, value, x + 15, y + 65, UI_TEXT, 0.92, 2, width - 28)
    ui_text(image, sublabel, x + 15, y + height - 12, UI_MUTED, 0.34, 1, width - 28)


def status_palette(status: str) -> tuple[tuple[int, int, int], str]:
    if status == "DROWSINESS ALERT":
        return UI_RED, "DROWSINESS ALERT"
    if status == "NORMAL - EYES OPEN":
        return UI_GREEN, "NORMAL"
    if status == "EYES CLOSED - CHECKING":
        return UI_AMBER, "CLOSURE CHECK"
    if status == "CALIBRATING - KEEP EYES OPEN":
        return UI_BLUE, "CALIBRATING"
    if status == "FACE NOT DETECTED":
        return UI_AMBER, "FACE NOT DETECTED"
    if status == "MOVE CLOSER - FACE TOO SMALL":
        return UI_AMBER, "MOVE CLOSER"
    return UI_AMBER, "CHECK CAMERA"


def status_hint(status: str) -> str:
    hints = {
        "NORMAL - EYES OPEN": "Eye signals are within the normal monitoring range.",
        "EYES CLOSED - CHECKING": "Monitoring the duration of eye closure.",
        "DROWSINESS ALERT": "Closure threshold reached. Hardware alert is active.",
        "FACE NOT DETECTED": "Move into the camera view and face the webcam.",
        "MOVE CLOSER - FACE TOO SMALL": "Move closer until your face is clearly visible.",
        "CHECK CAMERA VIEW / EYE VISIBILITY": "Adjust your face position and camera angle.",
        "EYE SIGNAL UNCERTAIN": "Eye measurements do not agree. Check visibility.",
        "EYE LANDMARKS UNCERTAIN": "Landmarks are unclear. Improve lighting or positioning.",
        "CALIBRATING - KEEP EYES OPEN": "Look straight at the camera with both eyes open.",
    }
    return hints.get(status, "Monitoring the camera feed.")


def fit_camera_frame(frame: np.ndarray, target_width: int, target_height: int) -> np.ndarray:
    """Fit the camera image into a fixed preview area without stretching it."""
    preview = np.zeros((target_height, target_width, 3), dtype=np.uint8)
    fh, fw = frame.shape[:2]
    if fw <= 0 or fh <= 0:
        return preview

    scale = min(target_width / fw, target_height / fh)
    resized_width = max(1, int(fw * scale))
    resized_height = max(1, int(fh * scale))
    resized = cv2.resize(frame, (resized_width, resized_height), interpolation=cv2.INTER_AREA)
    x_offset = (target_width - resized_width) // 2
    y_offset = (target_height - resized_height) // 2
    preview[y_offset:y_offset + resized_height, x_offset:x_offset + resized_width] = resized
    return preview


def render_dashboard(
    camera_frame: np.ndarray,
    status: str,
    left_ear: Optional[float],
    right_ear: Optional[float],
    closed_duration: float,
    arduino_connected: bool,
    camera_fps: float,
    camera_resolution: tuple[int, int],
    left_threshold: float,
    right_threshold: float,
    calibration_active: bool,
    calibration_started: float,
    calibration_message: str,
    alarm: bool,
) -> np.ndarray:
    """Compose the dark-blue dashboard without changing detection decisions."""
    canvas = np.full((UI_HEIGHT, UI_WIDTH, 3), UI_BG, dtype=np.uint8)

    # Header.
    cv2.rectangle(canvas, (0, 0), (UI_WIDTH, 78), UI_PANEL, -1)
    cv2.rectangle(canvas, (0, 76), (UI_WIDTH, 79), UI_BLUE, -1)
    cv2.circle(canvas, (38, 38), 19, UI_BLUE, -1, cv2.LINE_AA)
    cv2.circle(canvas, (38, 38), 8, UI_BG, 2, cv2.LINE_AA)
    cv2.circle(canvas, (38, 38), 3, UI_CYAN, -1, cv2.LINE_AA)
    ui_text(canvas, "MICROSLEEP PREVENTION", 70, 35, UI_TEXT, 0.68, 2, 470)
    ui_text(canvas, "AI DRIVER DROWSINESS MONITORING SYSTEM", 70, 58, UI_MUTED, 0.36, 1, 470)

    # Offline processing chip.
    ui_panel(canvas, 1000, 22, 230, 34, UI_CARD, UI_BORDER)
    cv2.circle(canvas, (1018, 39), 5, UI_GREEN, -1, cv2.LINE_AA)
    ui_text(canvas, "LOCAL / OFFLINE PROCESSING", 1032, 44, UI_CYAN, 0.37, 1, 185)

    # Main camera panel.
    ui_panel(canvas, 24, 96, 840, 584)
    ui_text(canvas, "LIVE CAMERA PREVIEW", 42, 128, UI_TEXT, 0.52, 1, 390)
    ui_text(canvas, "FACE MESH TRACKING", 680, 128, UI_CYAN, 0.37, 1, 160)
    cv2.circle(canvas, (663, 123), 5, UI_GREEN, -1, cv2.LINE_AA)

    preview_x, preview_y = 42, 148
    preview_w, preview_h = 804, 452
    preview = fit_camera_frame(camera_frame, preview_w, preview_h)
    canvas[preview_y:preview_y + preview_h, preview_x:preview_x + preview_w] = preview
    cv2.rectangle(
        canvas, (preview_x, preview_y),
        (preview_x + preview_w, preview_y + preview_h),
        UI_BORDER, 1
    )

    # Camera panel footer.
    ui_text(canvas, "POSITION: EYE LEVEL", 44, 635, UI_MUTED, 0.38, 1, 220)
    ui_text(canvas, "RECOMMENDED DISTANCE: ABOUT 60-90 CM", 44, 658, UI_MUTED, 0.38, 1, 400)
    ui_text(canvas, "C  CALIBRATE", 660, 635, UI_CYAN, 0.42, 1, 150)
    ui_text(canvas, "Q  QUIT", 760, 658, UI_MUTED, 0.38, 1, 90)

    # Status panel.
    accent, short_status = status_palette(status)
    ui_panel(canvas, 884, 96, 372, 112)
    ui_text(canvas, "DETECTION STATUS", 902, 123, UI_MUTED, 0.39, 1, 220)
    cv2.rectangle(canvas, (902, 140), (1238, 143), UI_BORDER, -1)
    cv2.rectangle(canvas, (902, 140), (902 + 336, 143), accent, -1)
    ui_text(canvas, short_status, 902, 180, accent, 0.90, 2, 330)
    ui_text(canvas, status_hint(status), 902, 197, UI_MUTED, 0.34, 1, 336)

    # EAR metric cards.
    left_value = f"{left_ear:.3f}" if left_ear is not None else "--"
    right_value = f"{right_ear:.3f}" if right_ear is not None else "--"
    ui_metric_card(
        canvas, 884, 222, 180, 108,
        "LEFT EYE EAR", left_value,
        f"Limit: {left_threshold:.2f}", UI_CYAN
    )
    ui_metric_card(
        canvas, 1076, 222, 180, 108,
        "RIGHT EYE EAR", right_value,
        f"Limit: {right_threshold:.2f}", UI_BLUE
    )

    # Closure timer and progress indicator.
    ui_panel(canvas, 884, 344, 372, 112)
    ui_text(canvas, "EYE-CLOSURE TIMER", 902, 371, UI_MUTED, 0.39, 1, 250)
    ui_text(canvas, f"{closed_duration:.1f}s", 902, 416, UI_TEXT, 1.02, 2, 180)
    ui_text(canvas, f"TRIGGER: {CLOSED_EYE_SECONDS:.1f}s", 1090, 410, UI_CYAN, 0.42, 1, 150)
    bar_x, bar_y, bar_w, bar_h = 902, 430, 336, 10
    cv2.rectangle(canvas, (bar_x, bar_y), (bar_x + bar_w, bar_y + bar_h), UI_BG, -1)
    progress = min(1.0, max(0.0, closed_duration / CLOSED_EYE_SECONDS))
    if progress > 0:
        cv2.rectangle(
            canvas, (bar_x, bar_y),
            (bar_x + int(bar_w * progress), bar_y + bar_h),
            UI_RED if alarm else UI_BLUE, -1
        )

    # System connection panel.
    ui_panel(canvas, 884, 470, 372, 96)
    ui_text(canvas, "SYSTEM CONNECTIONS", 902, 497, UI_MUTED, 0.39, 1, 250)
    cv2.circle(canvas, (908, 526), 5, UI_GREEN, -1, cv2.LINE_AA)
    ui_text(canvas, "WEBCAM CONNECTED", 922, 531, UI_GREEN, 0.43, 1, 150)
    arduino_color = UI_GREEN if arduino_connected else UI_AMBER
    arduino_label = "ARDUINO CONNECTED" if arduino_connected else "ARDUINO OFFLINE"
    cv2.circle(canvas, (1090, 526), 5, arduino_color, -1, cv2.LINE_AA)
    ui_text(canvas, arduino_label, 1104, 531, arduino_color, 0.40, 1, 140)
    cam_w, cam_h = camera_resolution
    ui_text(canvas, f"CAMERA  {cam_w} x {cam_h}     FPS  {camera_fps:.1f}",
            902, 553, UI_MUTED, 0.38, 1, 330)

    # Calibration / quick guide panel.
    ui_panel(canvas, 884, 580, 372, 100)
    ui_text(canvas, "CALIBRATION", 902, 607, UI_MUTED, 0.39, 1, 160)
    if calibration_active:
        progress = min(1.0, max(0.0, (time.monotonic() - calibration_started) / CALIBRATION_SECONDS))
        calibration_line = "CALIBRATING - KEEP BOTH EYES OPEN"
        cv2.rectangle(canvas, (902, 620), (1238, 627), UI_BG, -1)
        cv2.rectangle(canvas, (902, 620), (902 + int(336 * progress), 627), UI_BLUE, -1)
        ui_text(canvas, calibration_line, 902, 649, UI_CYAN, 0.37, 1, 336)
    else:
        ui_text(canvas, calibration_message, 902, 638, UI_CYAN, 0.36, 1, 336)
        ui_text(canvas, "Press C to recalibrate with eyes open", 902, 660, UI_MUTED, 0.35, 1, 336)

    # Footer.
    cv2.rectangle(canvas, (0, 692), (UI_WIDTH, UI_HEIGHT), UI_PANEL, -1)
    ui_text(canvas, "OFFLINE COMPUTER VISION  |  MEDIAPIPE FACE MESH  |  ARDUINO SERIAL 9600 BAUD",
            25, 711, UI_MUTED, 0.36, 1, 930)
    ui_text(canvas, "DARK BLUE INTERFACE", 1080, 711, UI_CYAN, 0.36, 1, 175)

    return canvas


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
    calibration_message = "Default threshold active; calibration recommended"

    fps_counter = 0
    fps_started = time.monotonic()
    displayed_fps = 0.0

    cv2.namedWindow(WINDOW_NAME, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW_NAME, UI_WIDTH, UI_HEIGHT)

    log("[OK] Using MediaPipe Face Mesh AI")
    log("[INFO] Press C in the dashboard window with eyes open to calibrate.")
    log("[INFO] Press Q in the dashboard window to quit.")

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

            dashboard = render_dashboard(
                camera_frame=frame,
                status=status,
                left_ear=avg_left,
                right_ear=avg_right,
                closed_duration=closed_duration,
                arduino_connected=(arduino is not None and arduino.is_open),
                camera_fps=displayed_fps,
                camera_resolution=(width, height),
                left_threshold=left_threshold,
                right_threshold=right_threshold,
                calibration_active=calibration_active,
                calibration_started=calibration_started,
                calibration_message=calibration_message,
                alarm=alarm,
            )

            cv2.imshow(WINDOW_NAME, dashboard)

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
