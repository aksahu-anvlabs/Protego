import re
from java import jclass

Bundle = jclass("android.os.Bundle")
Handler = jclass("android.os.Handler")
Looper = jclass("android.os.Looper")
Intent = jclass("android.content.Intent")
Locale = jclass("java.util.Locale")
Runnable = jclass("java.lang.Runnable")
TextToSpeech = jclass("android.speech.tts.TextToSpeech")
OnInitListener = jclass("android.speech.tts.TextToSpeech$OnInitListener")
SpeechRecognizer = jclass("android.speech.SpeechRecognizer")
RecognitionListener = jclass("android.speech.RecognitionListener")
RecognizerIntent = jclass("android.speech.RecognizerIntent")

from java import jclass, jarray, jbyte, dynamic_proxy
import array
import math
import threading
import time

Context = jclass("android.content.Context")
Sensor = jclass("android.hardware.Sensor")
SensorManager = jclass("android.hardware.SensorManager")
SensorEventListener = jclass("android.hardware.SensorEventListener")
AudioRecord = jclass("android.media.AudioRecord")
AudioFormat = jclass("android.media.AudioFormat")
AudioSource = jclass("android.media.MediaRecorder$AudioSource")
PackageManager = jclass("android.content.pm.PackageManager")
ManifestPermission = jclass("android.Manifest$permission")

class PythonSoundAmplitudeDetector:
    # Audio capture settings (16 kHz mono, 16-bit PCM)
    SAMPLE_RATE = 16000
    CHUNK_MS = 50                     # 20 amplitude checks per second

    # Amplitude spike thresholds (16-bit PCM range: 0 to 32767)
    MIN_RAW_RMS = 4200.0              # catches claps, slaps, and sharp vocal bursts
    MIN_SHARP_RMS = 1400.0            # high-frequency energy (rejects low-freq wind/hand rub)
    MIN_RMS_DELTA = 2800.0            # sudden jump above ambient RMS baseline
    MIN_SPIKE_RATIO = 3.0             # current RMS must be >= 3.0x baseline
    BASELINE_ALPHA = 0.08             # ambient smoothing speed
    WARMUP_MS = 1200                  # ignore initial mic hardware startup pop

    def __init__(self, context, on_spike=None, debug: bool = True):
        self.context = context
        self.on_spike = on_spike
        self.debug = debug

        self._lock = threading.Lock()
        self._running = False
        self._thread = None
        self._audio_record = None

        self.current_rms = 0.0
        self.current_sharp_rms = 0.0
        self.current_peak = 0
        self.current_db = -90.0
        self.baseline_rms = 300.0

        self.last_spike_ms = 0
        self.last_spike_info = {}

        # Tracks highest recent loudness for debug visibility
        self.recent_max_rms = 0.0
        self.recent_max_sharp = 0.0
        self.recent_max_ms = 0

    def _log(self, msg: str):
        if self.debug:
            print(msg, flush=True)

    def has_permission(self) -> bool:
        granted = self.context.checkSelfPermission(ManifestPermission.RECORD_AUDIO)
        return granted == PackageManager.PERMISSION_GRANTED

    def request_permission_if_needed(self, request_code: int = 1001) -> bool:
        if self.has_permission():
            return True
        if hasattr(self.context, "requestPermissions"):
            self._log("[SOUND] Requesting RECORD_AUDIO permission...")
            self.context.requestPermissions([ManifestPermission.RECORD_AUDIO], request_code)
        else:
            self._log("[SOUND] Grant Microphone permission in Android Settings.")
        return False

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> bool:
        if self._running:
            return True

        if not self.has_permission():
            self._log("[SOUND] Cannot start: RECORD_AUDIO permission not granted.")
            self.request_permission_if_needed()
            return False

        channel = AudioFormat.CHANNEL_IN_MONO
        encoding = AudioFormat.ENCODING_PCM_16BIT
        sample_rate = self.SAMPLE_RATE

        min_buf = AudioRecord.getMinBufferSize(sample_rate, channel, encoding)
        if min_buf <= 0:
            sample_rate = 44100
            min_buf = AudioRecord.getMinBufferSize(sample_rate, channel, encoding)

        if min_buf <= 0:
            self._log(f"[SOUND] AudioRecord unsupported (min_buf={min_buf}).")
            return False

        chunk_bytes = int(sample_rate * (self.CHUNK_MS / 1000.0)) * 2
        chunk_bytes &= ~1
        record_buf_size = max(min_buf * 2, chunk_bytes * 2)

        audio_record = AudioRecord(
            AudioSource.MIC,
            sample_rate,
            channel,
            encoding,
            record_buf_size,
        )

        if audio_record.getState() != AudioRecord.STATE_INITIALIZED:
            self._log("[SOUND] Failed to initialize AudioRecord.")
            audio_record.release()
            return False

        self._audio_record = audio_record
        self._running = True
        self._audio_record.startRecording()

        self._thread = threading.Thread(
            target=self._capture_loop,
            args=(chunk_bytes,),
            daemon=True,
        )
        self._thread.start()
        self._log(f"[SOUND] Listening at {sample_rate} Hz (chunk={chunk_bytes} bytes).")
        return True

    def stop(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

        if self._audio_record is not None:
            try:
                self._audio_record.stop()
            except Exception:
                pass
            try:
                self._audio_record.release()
            except Exception:
                pass
            self._audio_record = None

    def had_recent_spike(self, window_ms: int = 1200, now_ms: int = None):
        if now_ms is None:
            now_ms = int(time.monotonic() * 1000)

        with self._lock:
            if self.last_spike_ms > 0 and (now_ms - self.last_spike_ms) <= window_ms:
                return True, dict(self.last_spike_info)
            return False, {}

    def get_recent_peaks(self, now_ms: int = None):
        if now_ms is None:
            now_ms = int(time.monotonic() * 1000)
        with self._lock:
            if now_ms - self.recent_max_ms <= 2500:
                return self.recent_max_rms, self.recent_max_sharp
            return self.current_rms, self.current_sharp_rms

    def _capture_loop(self, chunk_bytes: int):
        raw_buf = jarray(jbyte)(chunk_bytes)
        start_ms = int(time.monotonic() * 1000)
        baseline_ready = False

        while self._running and self._audio_record is not None:
            bytes_read = self._audio_record.read(raw_buf, 0, chunk_bytes)
            if bytes_read <= 3:
                continue

            usable_bytes = bytes_read & ~1
            samples = array.array("h")
            samples.frombytes(bytes(raw_buf)[:usable_bytes])
            n = len(samples)
            if n < 2:
                continue

            peak = max(abs(min(samples)), abs(max(samples)))
            rms = math.sqrt(sum(s * s for s in samples) / n)

            # High-pass filter: rejects low-frequency wind & hand rumble across mic hole
            hf_sq_sum = 0.0
            for i in range(1, n):
                diff = (samples[i] - samples[i - 1]) * 0.5
                hf_sq_sum += diff * diff
            sharp_rms = math.sqrt(hf_sq_sum / (n - 1))

            db = 20.0 * math.log10(max(rms, 1.0) / 32767.0)
            now_ms = int(time.monotonic() * 1000)

            if now_ms - start_ms < self.WARMUP_MS:
                if not baseline_ready:
                    self.baseline_rms = max(rms, 150.0)
                    baseline_ready = True
                else:
                    self.baseline_rms = 0.8 * self.baseline_rms + 0.2 * rms
                continue

            baseline_floor = max(self.baseline_rms, 200.0)
            delta_rms = rms - self.baseline_rms
            ratio = rms / baseline_floor

            is_spike = (
                rms >= self.MIN_RAW_RMS
                and sharp_rms >= self.MIN_SHARP_RMS
                and delta_rms >= self.MIN_RMS_DELTA
                and ratio >= self.MIN_SPIKE_RATIO
            )

            with self._lock:
                self.current_rms = rms
                self.current_sharp_rms = sharp_rms
                self.current_peak = peak
                self.current_db = db

                if now_ms - self.recent_max_ms > 2000 or rms > self.recent_max_rms:
                    self.recent_max_rms = rms
                    self.recent_max_sharp = sharp_rms
                    self.recent_max_ms = now_ms

                if is_spike:
                    spike_info = {
                        "rms": rms,
                        "sharp_rms": sharp_rms,
                        "baseline_rms": self.baseline_rms,
                        "delta_rms": delta_rms,
                        "ratio": ratio,
                        "peak": peak,
                        "db": db,
                        "timestamp_ms": now_ms,
                    }
                    self.last_spike_ms = now_ms
                    self.last_spike_info = spike_info
                else:
                    self.baseline_rms = (
                        (1.0 - self.BASELINE_ALPHA) * self.baseline_rms
                        + self.BASELINE_ALPHA * rms
                    )

            if is_spike:
                self._log(
                    f"[SOUND SPIKE] RawRMS={rms:.0f} | SharpRMS={sharp_rms:.0f} "
                    f"(base={self.baseline_rms:.0f}, +{delta_rms:.0f}, {ratio:.1f}x) | {db:.1f} dBFS"
                )
                if self.on_spike is not None:
                    self.on_spike(spike_info)

class PythonFallAndCrashDetector(dynamic_proxy(SensorEventListener)):
    IDLE = 0
    FREE_FALL = 1
    WAIT_STILL = 2

    # --- Fall thresholds (ignores sound completely) ---
    FREE_FALL_THRESHOLD = 3.5         # m/s^2
    MIN_FREE_FALL_MS = 100            # ~5 cm minimum drop height
    MAX_FREE_FALL_MS = 1500
    SOFT_IMPACT_THRESHOLD = 13.0      # m/s^2 (bed / soft landing)
    HARD_IMPACT_THRESHOLD = 32.0      # m/s^2 (hard drop)
    FALL_GYRO_THRESHOLD = 3.0         # rad/s

    # --- Accident thresholds (requires motion + rotation + sound spike) ---
    ACCIDENT_ACCEL_THRESHOLD = 24.0   # m/s^2 (raise to ~45.0 for real crashes)
    ACCIDENT_GYRO_THRESHOLD = 4.0     # rad/s
    GESTURE_WINDOW_MS = 450
    FREE_FALL_BLOCK_MS = 800
    SOUND_ACCIDENT_WINDOW_MS = 1200   # sound spike allowed within +/- 1.2s of twist

    # --- Post-impact settle & stillness windows ---
    PEAK_TRACK_WINDOW_MS = 700
    MAX_SETTLE_WAIT_MS = 3000         # 3.0s to finish swing/clap and steady hand
    STILLNESS_TOLERANCE = 2.5         # m/s^2 deviation from 9.81 (allows hand tremor)
    STILLNESS_GYRO_LIMIT = 1.0        # rad/s max rotation while holding still
    STILLNESS_DURATION_MS = 1000      # 1.0 second stationary to confirm
    MAX_JITTER_FRAMES = 5
    POST_EVENT_COOLDOWN_MS = 1000

    def __init__(self, context, on_event_confirmed, sound_detector=None, debug: bool = True):
        super().__init__()
        self.on_event_confirmed = on_event_confirmed
        self.sound_detector = sound_detector
        self.debug = debug
        self.sensor_manager = context.getSystemService(Context.SENSOR_SERVICE)
        self.accelerometer = self.sensor_manager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        self.gyroscope = self.sensor_manager.getDefaultSensor(Sensor.TYPE_GYROSCOPE)

        self.state = self.IDLE
        self.state_timestamp = 0
        self.still_start_ms = 0
        self.jitter_frames = 0
        self.cooldown_until_ms = 0

        self.last_gyro_mag = 0.0
        self.last_free_fall_ms = 0
        self.last_accel_spike_ms = 0
        self.last_gyro_spike_ms = 0
        self.peak_accel = 0.0
        self.peak_gyro = 0.0
        self.detected_type = "UNKNOWN"

        self.accident_sound_confirmed = False
        self.accident_sound_info = {}
        self._first_sample_logged = False

    def _log(self, msg: str):
        if self.debug:
            print(msg, flush=True)

    def start(self):
        self._log(
            f"[SENSOR] Starting | Accel={self.accelerometer is not None}, "
            f"Gyro={self.gyroscope is not None}"
        )
        if self.accelerometer is not None:
            self.sensor_manager.registerListener(
                self, self.accelerometer, SensorManager.SENSOR_DELAY_GAME
            )
        if self.gyroscope is not None:
            self.sensor_manager.registerListener(
                self, self.gyroscope, SensorManager.SENSOR_DELAY_GAME
            )

    def stop(self):
        self.sensor_manager.unregisterListener(self)
        self._reset_to_idle()

    def _reset_to_idle(self):
        self.state = self.IDLE
        self.still_start_ms = 0
        self.jitter_frames = 0
        self.last_accel_spike_ms = 0
        self.last_gyro_spike_ms = 0
        self.peak_accel = 0.0
        self.peak_gyro = 0.0
        self.accident_sound_confirmed = False
        self.accident_sound_info = {}

    def onSensorChanged(self, event):
        now_ms = int(time.monotonic() * 1000)
        sensor_type = event.sensor.getType()
        values = event.values

        if not self._first_sample_logged:
            self._first_sample_logged = True
            self._log("[SENSOR] Receiving live sensor events.")

        if sensor_type == Sensor.TYPE_GYROSCOPE:
            wx, wy, wz = values[0], values[1], values[2]
            self.last_gyro_mag = math.sqrt(wx * wx + wy * wy + wz * wz)

        elif sensor_type == Sensor.TYPE_ACCELEROMETER:
            ax, ay, az = values[0], values[1], values[2]
            accel_mag = math.sqrt(ax * ax + ay * ay + az * az)
            self._process_state(accel_mag, self.last_gyro_mag, now_ms)

    def _classify_fall(self, peak_accel: float, peak_gyro: float) -> str:
        if peak_accel >= self.HARD_IMPACT_THRESHOLD and peak_gyro >= self.FALL_GYRO_THRESHOLD:
            return "PHONE_FALL"
        return "NORMAL_FALL"

    def _check_accident_sound(self, now_ms: int):
        if self.sound_detector is None or not self.sound_detector.is_running:
            return
        if self.accident_sound_confirmed:
            return
        has_spike, info = self.sound_detector.had_recent_spike(
            window_ms=self.SOUND_ACCIDENT_WINDOW_MS,
            now_ms=now_ms,
        )
        if has_spike:
            self.accident_sound_confirmed = True
            self.accident_sound_info = info
            self._log("[STATE] Accident sound spike linked!")

    def _enter_wait_still(self, event_type: str, now_ms: int):
        self.detected_type = event_type
        self.state = self.WAIT_STILL
        self.state_timestamp = now_ms
        self.still_start_ms = 0
        self.jitter_frames = 0
        self.last_accel_spike_ms = 0
        self.last_gyro_spike_ms = 0
        self.accident_sound_confirmed = False
        self.accident_sound_info = {}

        if event_type == "SEVERE_IMPACT_OR_ACCIDENT":
            self._check_accident_sound(now_ms)

        self._log(
            f"[STATE] Candidate '{event_type}' (accel={self.peak_accel:.1f}, "
            f"gyro={self.peak_gyro:.1f}, sound_ok={self.accident_sound_confirmed}) -> settling..."
        )

    def _process_state(self, accel: float, gyro: float, now_ms: int):
        if now_ms < self.cooldown_until_ms:
            return

        if self.state == self.IDLE:
            if accel < self.FREE_FALL_THRESHOLD:
                self.state = self.FREE_FALL
                self.state_timestamp = now_ms
                self.last_free_fall_ms = now_ms
                self.peak_accel = 0.0
                self.peak_gyro = 0.0
                self.last_accel_spike_ms = 0
                self.last_gyro_spike_ms = 0
                return

            if self.last_free_fall_ms and (now_ms - self.last_free_fall_ms < self.FREE_FALL_BLOCK_MS):
                return

            if accel >= self.ACCIDENT_ACCEL_THRESHOLD:
                self.last_accel_spike_ms = now_ms
                if accel > self.peak_accel:
                    self.peak_accel = accel

            if gyro >= self.ACCIDENT_GYRO_THRESHOLD:
                self.last_gyro_spike_ms = now_ms
                if gyro > self.peak_gyro:
                    self.peak_gyro = gyro

            if self.last_accel_spike_ms and (now_ms - self.last_accel_spike_ms > self.GESTURE_WINDOW_MS):
                self.last_accel_spike_ms = 0
                self.peak_accel = 0.0
            if self.last_gyro_spike_ms and (now_ms - self.last_gyro_spike_ms > self.GESTURE_WINDOW_MS):
                self.last_gyro_spike_ms = 0
                self.peak_gyro = 0.0

            if (
                self.last_accel_spike_ms > 0
                and self.last_gyro_spike_ms > 0
                and abs(self.last_accel_spike_ms - self.last_gyro_spike_ms) <= self.GESTURE_WINDOW_MS
            ):
                self._enter_wait_still("SEVERE_IMPACT_OR_ACCIDENT", now_ms)

        elif self.state == self.FREE_FALL:
            if accel < self.FREE_FALL_THRESHOLD:
                self.last_free_fall_ms = now_ms

            fall_duration = now_ms - self.state_timestamp

            if fall_duration > self.MAX_FREE_FALL_MS:
                self._reset_to_idle()
            elif accel >= self.SOFT_IMPACT_THRESHOLD:
                if fall_duration < self.MIN_FREE_FALL_MS:
                    self._log(f"[DROP] Ignored short free-fall ({fall_duration} ms)")
                    self._reset_to_idle()
                else:
                    self.peak_accel = accel
                    self.peak_gyro = gyro
                    fall_type = self._classify_fall(self.peak_accel, self.peak_gyro)
                    self._enter_wait_still(fall_type, now_ms)

        elif self.state == self.WAIT_STILL:
            elapsed = now_ms - self.state_timestamp

            if (
                self.detected_type == "SEVERE_IMPACT_OR_ACCIDENT"
                and elapsed <= self.SOUND_ACCIDENT_WINDOW_MS
            ):
                self._check_accident_sound(now_ms)

            if elapsed < self.PEAK_TRACK_WINDOW_MS:
                if accel > self.peak_accel:
                    self.peak_accel = accel
                if gyro > self.peak_gyro:
                    self.peak_gyro = gyro
                if self.detected_type in ("NORMAL_FALL", "PHONE_FALL"):
                    self.detected_type = self._classify_fall(self.peak_accel, self.peak_gyro)

            is_now_still = (
                abs(accel - SensorManager.GRAVITY_EARTH) < self.STILLNESS_TOLERANCE
                and gyro < self.STILLNESS_GYRO_LIMIT
            )

            if is_now_still:
                self.jitter_frames = 0
                if self.still_start_ms == 0:
                    self.still_start_ms = now_ms
                elif now_ms - self.still_start_ms >= self.STILLNESS_DURATION_MS:
                    if (
                        self.detected_type == "SEVERE_IMPACT_OR_ACCIDENT"
                        and self.sound_detector is not None
                        and not self.accident_sound_confirmed
                    ):
                        max_rms, max_sharp = self.sound_detector.get_recent_peaks(now_ms)
                        query_user(1)
                        self._log(
                            f"[CANCEL] Settled, but no sound spike "
                            f"(peak RawRMS={max_rms:.0f}, SharpRMS={max_sharp:.0f})."
                        )
                        self._reset_to_idle()
                        return

                    sound_note = ""
                    if self.detected_type == "SEVERE_IMPACT_OR_ACCIDENT" and self.accident_sound_info:
                        sound_note = (
                            f", Sound +{self.accident_sound_info.get('delta_rms', 0):.0f} RMS "
                            f"({self.accident_sound_info.get('db', -90):.1f} dBFS)"
                        )

                    self._log(
                        f"[CONFIRMED] {self.detected_type} | "
                        f"Peak Accel: {self.peak_accel:.1f} m/s^2, "
                        f"Peak Gyro: {self.peak_gyro:.1f} rad/s{sound_note}"
                    )
                    event_to_send = self.detected_type
                    self._reset_to_idle()
                    self.cooldown_until_ms = now_ms + self.POST_EVENT_COOLDOWN_MS
                    self.on_event_confirmed(event_to_send)
            else:
                if self.still_start_ms == 0:
                    if elapsed > self.MAX_SETTLE_WAIT_MS:
                        self._log(f"[CANCEL] Never settled after '{self.detected_type}'")
                        self._reset_to_idle()
                else:
                    self.jitter_frames += 1
                    if self.jitter_frames >= self.MAX_JITTER_FRAMES:
                        if elapsed <= self.MAX_SETTLE_WAIT_MS:
                            self.still_start_ms = 0
                            self.jitter_frames = 0
                        else:
                            self._log(f"[CANCEL] Movement detected during stillness for '{self.detected_type}'")
                            self._reset_to_idle()

    def onAccuracyChanged(self, sensor, accuracy):
        pass



def handle_incident(event_type: str):
    if event_type == "NORMAL_FALL":
        print("Normal fall detected (e.g., dropped onto bed/soft surface)!", flush=True)
        query_user(3)
    elif event_type == "PHONE_FALL":
        print("Hard phone drop detected!", flush=True)
        query_user(2)
    elif event_type == "SEVERE_IMPACT_OR_ACCIDENT":
        print("High-G impact or possible accident detected (motion + sound confirmed)!", flush=True)
        query_user(1)

context = jclass("org.anvlabs.anvpy.NewActivity").ctx

_main_handler = Handler(Looper.getMainLooper())

class _PyRunnable(dynamic_proxy(Runnable)):
    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            self._fn()
        except Exception as e:
            print(f"[MAIN_THREAD] Error: {e}", flush=True)


def run_on_main_thread(fn, wait: bool = False, timeout: float = 2.0):
    if not wait:
        _main_handler.post(_PyRunnable(fn))
        return

    done = threading.Event()

    def _wrapped():
        try:
            fn()
        finally:
            done.set()

    _main_handler.post(_PyRunnable(_wrapped))
    done.wait(timeout=timeout)


class AndroidSpeechAssistant:
    # Matches valid confirmations while blocking negated/distress phrases like "not okay"
    SAFE_PATTERN = re.compile(
        r"\b(ok|okay|yes|yeah|yep|yup|fine|alright|all right|good|safe|cancel|false alarm)\b"
    )
    DISTRESS_PATTERN = re.compile(
        r"\b(help|emergency|ambulance|hurt|injured|"
        r"not ok|not okay|not fine|not alright|not all right|not good|not safe)\b"
    )

    def __init__(self, context, debug: bool = True):
        self.context = context
        self.debug = debug
        self._tts = None
        self._tts_ready = threading.Event()
        self._tts_ok = False
        self._utterance_counter = 0
        self._init_tts()

    def _log(self, msg: str):
        if self.debug:
            print(msg, flush=True)

    def _init_tts(self):
        assistant = self

        class _TtsInitListener(dynamic_proxy(OnInitListener)):
            def onInit(self, status):
                if status == TextToSpeech.SUCCESS:
                    assistant._tts_ok = True
                    try:
                        assistant._tts.setLanguage(Locale.getDefault())
                    except Exception:
                        pass
                    assistant._log("[TTS] TextToSpeech ready.")
                else:
                    assistant._log(f"[TTS] Initialization failed (status={status}).")
                assistant._tts_ready.set()

        self._tts_init_listener = _TtsInitListener()

        def _create():
            self._tts = TextToSpeech(self.context, self._tts_init_listener)

        run_on_main_thread(_create)

    def speak(self, text: str, wait_for_done: bool = True):
        if not self._tts_ready.wait(timeout=3.0) or not self._tts_ok or self._tts is None:
            self._log(f"[TTS] Unavailable; skipped speaking: {text}")
            return

        self._utterance_counter += 1
        utterance_id = f"anvpy_utt_{self._utterance_counter}"
        self._log(f"[TTS] Speaking: {text}")

        # Explicit Bundle() avoids ambiguous Java overload resolution in Chaquopy
        self._tts.speak(text, TextToSpeech.QUEUE_FLUSH, Bundle(), utterance_id)

        if not wait_for_done:
            return

        # Wait briefly for TTS audio output to begin
        start_deadline = time.monotonic() + 1.5
        while time.monotonic() < start_deadline:
            if self._tts.isSpeaking():
                break
            time.sleep(0.05)

        # Wait until TTS finishes speaking (capped at 12s as a safety guard)
        finish_deadline = time.monotonic() + 12.0
        while self._tts.isSpeaking() and time.monotonic() < finish_deadline:
            time.sleep(0.1)

        # Short acoustic tail so the mic doesn't capture TTS echo
        time.sleep(0.35)

    @classmethod
    def is_valid_safe_response(cls, texts) -> bool:
        for raw in texts:
            text = raw.strip().lower()
            if not text:
                continue
            if cls.DISTRESS_PATTERN.search(text):
                return False
            if cls.SAFE_PATTERN.search(text):
                return True
        return False

    def listen_for_safe_response(self, timeout_sec: float = 15.0):
        """
        Listens for up to `timeout_sec` seconds, automatically restarting Android's
        SpeechRecognizer if it times out early on silence (~5s).
        Returns (is_safe: bool, matched_text: str | None).
        """
        available_holder = [False]
        run_on_main_thread(
            lambda: available_holder.__setitem__(
                0, bool(SpeechRecognizer.isRecognitionAvailable(self.context))
            ),
            wait=True,
        )
        if not available_holder[0]:
            self._log("[STT] SpeechRecognizer unavailable on device; waiting out interval.")
            time.sleep(timeout_sec)
            return False, None

        deadline = time.monotonic() + timeout_sec

        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            if remaining < 1.0:
                time.sleep(max(0.0, remaining))
                break

            session_done = threading.Event()
            state = {"safe": False, "text": None, "error": None}
            recognizer_holder = [None]
            assistant = self

            class _Listener(dynamic_proxy(RecognitionListener)):
                def onReadyForSpeech(self, params):
                    assistant._log("[STT] Listening for user response...")

                def onBeginningOfSpeech(self):
                    pass

                def onRmsChanged(self, rmsdB):
                    pass

                def onBufferReceived(self, buffer):
                    pass

                def onEndOfSpeech(self):
                    pass

                def onError(self, error):
                    state["error"] = int(error)
                    assistant._log(f"[STT] Session ended with error code: {error}")
                    session_done.set()

                def onResults(self, results):
                    texts = []
                    if results is not None:
                        matches = results.getStringArrayList(
                            SpeechRecognizer.RESULTS_RECOGNITION
                        )
                        if matches is not None:
                            texts = [str(matches.get(i)) for i in range(matches.size())]

                    assistant._log(f"[STT] Heard: {texts}")
                    if texts and assistant.is_valid_safe_response(texts):
                        state["safe"] = True
                        state["text"] = texts[0]
                    session_done.set()

                def onPartialResults(self, partialResults):
                    pass

                def onEvent(self, eventType, params):
                    pass

            # Keep strong Python reference to the proxy for the full session
            listener = _Listener()

            def _start_session():
                sr = SpeechRecognizer.createSpeechRecognizer(self.context)
                sr.setRecognitionListener(listener)

                intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                intent.putExtra(
                    RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                    RecognizerIntent.LANGUAGE_MODEL_FREE_FORM,
                )
                intent.putExtra(
                    RecognizerIntent.EXTRA_LANGUAGE,
                    Locale.getDefault().toString(),
                )
                intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5)
                intent.putExtra(
                    RecognizerIntent.EXTRA_CALLING_PACKAGE,
                    self.context.getPackageName(),
                )

                recognizer_holder[0] = sr
                sr.startListening(intent)

            def _stop_session():
                sr = recognizer_holder[0]
                if sr is not None:
                    try:
                        sr.cancel()
                    except Exception:
                        pass
                    try:
                        sr.destroy()
                    except Exception:
                        pass
                    recognizer_holder[0] = None

            run_on_main_thread(_start_session, wait=True)
            session_done.wait(timeout=max(0.1, deadline - time.monotonic()))
            run_on_main_thread(_stop_session, wait=True)

            if state["safe"]:
                return True, state["text"]

            # Brief backoff before retrying inside the remaining 15-second window
            if time.monotonic() < deadline:
                time.sleep(min(0.4, max(0.0, deadline - time.monotonic())))

        return False, None


_speech_assistant = AndroidSpeechAssistant(context, debug=True)
_sound_detector = None
_detector = None
_query_lock = threading.Lock()
_mode1_active = False


def call_medical():
    print("[EMERGENCY] No valid response after 10 attempts. Calling medical services!", flush=True)
    f = open("data.json", "w")
    # sample examples
    f.write("['Amar Kumar',7750055149, 9937660423, 20.1825, 85.6169]")
    f.close()
    # sample coordinates
    # TODO: Trigger emergency call / SMS / location dispatch here


def _run_mode1_escalation():
    global _mode1_active
    max_attempts = 2
    wait_seconds = 5.0

    # Release AudioRecord so SpeechRecognizer has exclusive mic access
    was_sound_running = _sound_detector is not None and _sound_detector.is_running
    if was_sound_running:
        _sound_detector.stop()
        time.sleep(0.2)

    try:
        for attempt in range(1, max_attempts + 1):
            print(f"[ALERT] Mode 1 check {attempt}/{max_attempts}", flush=True)
            prompt = (
                "Accident detected. Are you alright? Please say yes or okay."
                if attempt == 1
                else "Are you alright? Please say yes or okay."
            )
            _speech_assistant.speak(prompt, wait_for_done=True)

            is_safe, heard = _speech_assistant.listen_for_safe_response(
                timeout_sec=wait_seconds
            )
            if is_safe:
                print(f"[ALERT] User confirmed safe ('{heard}'). Returning to normal.", flush=True)
                _speech_assistant.speak("Glad you are safe.", wait_for_done=False)
                return

        _speech_assistant.speak(
            "No response detected. Calling medical help now.", wait_for_done=True
        )
        call_medical()
    finally:
        with _query_lock:
            _mode1_active = False

        if was_sound_running and _sound_detector is not None:
            time.sleep(0.3)
            _sound_detector.start()


def query_user(mode: int):
    global _mode1_active

    with _query_lock:
        # Never interrupt an active emergency confirmation loop
        if _mode1_active:
            print(f"[QUERY] Ignoring mode {mode}; Mode 1 check already active.", flush=True)
            return

        if mode == 1:
            _mode1_active = True
            threading.Thread(target=_run_mode1_escalation, daemon=True).start()
            return

    prompts = {
        0: "Are you alright?",
        2: "Is your phone safe?",
        3: "What was that?",
    }
    message = prompts.get(mode)
    if message:
        threading.Thread(
            target=_speech_assistant.speak,
            args=(message, False),
            daemon=True,
        ).start()


def start():
    global _sound_detector, _detector
    _sound_detector = PythonSoundAmplitudeDetector(context, debug=True)
    _sound_detector.start()
    _detector = PythonFallAndCrashDetector(
        context,
        handle_incident,
        sound_detector=_sound_detector,
        debug=True,
    )
    _detector.start()

start()
# for bg service
