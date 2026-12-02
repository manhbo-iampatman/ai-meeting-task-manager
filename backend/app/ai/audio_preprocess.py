"""Tiền xử lý âm thanh TRỰC TIẾP TRONG RAM trước khi đưa vào Whisper STT.

Mục tiêu kỹ thuật (thuần `PyAV` + `numpy`, không phụ thuộc `scipy`):
1. Giải mã file bất kỳ sang mảng `float32` mono 16 kHz ngay trong RAM — TUYỆT ĐỐI KHÔNG sửa
   hay ghi đè file gốc trên đĩa, giữ nguyên 100% biên độ gốc cho `audio_mix.segments_rms`
   (phục vụ lọc tiếng vọng `speaker_merge.py`) và `write_mix` (file nghe lại).
2. Lọc thông cao (~80 Hz) bằng tích chập tuyến tính FFT Overlap-Add: triệt tiêu thành phần DC
   và tiếng ù trầm (quạt, nguồn điện 50 Hz, rung bàn < 80 Hz) mà không làm mỏng giọng nam.
3. Cổng chặn nhiễu (Noise Gate) + Tự động kích âm lượng giọng nói nhỏ (AGC + Soft Limiter):
   đo RMS từng khung 20 ms (`320` mẫu). Nếu `p95 < 0.0015` (tắt mic / im lặng) thì giữ nguyên
   KHÔNG khuếch đại để tránh kích tiếng xì nền thành ảo giác Whisper. Nếu có giọng nói nhỏ,
   đưa `p95` về mức chuẩn `~0.18` (tối đa `40x`), đóng nhẹ các khung chỉ có nhiễu nền tĩnh và
   nén mượt qua `np.tanh` trong biên an toàn `[-0.98, 0.98]`.
4. Bù nhẹ dải phụ âm cao (`1.2–4.5 kHz`, `+5.5 dB`) CÓ ĐIỀU KIỆN: chỉ kích hoạt khi tỷ lệ năng
   lượng dải cao (`> 1.5 kHz`) trên các khung có tiếng nói `< 3%` (mic tai nghe Bluetooth HFP
   bị đục/bí tiếng), giúp rõ phụ âm đầu/cuối tiếng Việt mà không làm chói file vốn đã sáng tiếng.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
HPF_CUTOFF_HZ = 80.0
HPF_ORDER = 8  # bậc 8 zero-phase (~48 dB/octave dưới 80 Hz, cắt sạch ù 40–50 Hz, giữ nguyên >= 110 Hz)

FRAME_MS = 20  # 20 ms = 320 mẫu ở 16 kHz
SILENCE_P95_THRESHOLD = 0.0015  # dưới ngưỡng này coi là track im lặng / tắt mic → không kích gain
MIN_ACTIVE_FRAMES = 5  # tối thiểu ~100 ms khung có tiếng nói (tránh kích gain vì 1 cú click mic 20 ms)
TARGET_SPEECH_P95 = 0.18  # mức RMS phân vị 95 trên các khung nói chuẩn an toàn cho Whisper
MAX_AGC_GAIN = 40.0  # giới hạn khuếch đại tối đa (+32 dB)
GATE_FLOOR_GAIN = 0.5  # đóng nhẹ các khung chỉ có nhiễu nền tĩnh khi kích AGC

MUFFLED_HF_RATIO_THRESHOLD = 0.03  # năng lượng > 1.5 kHz chiếm < 3% tổng năng lượng tiếng nói → bị đục
HIGH_SHELF_BOOST_DB = 5.5  # bù +5.5 dB cho dải phụ âm 1.2–4.5 kHz

SOFT_CLIP_KNEE = 0.65
SOFT_CLIP_LIMIT = 0.98


def _av_errors(av_mod) -> tuple[type[BaseException], ...]:
    """Lớp lỗi giải mã của PyAV (tương thích cả PyAV >= 14 `FFmpegError` và bản cũ `AVError`)."""
    errs = tuple(e for e in (getattr(av_mod, "FFmpegError", None), getattr(av_mod, "AVError", None)) if e is not None)
    return errs or (OSError,)


def _decode_to_mono_float32(source: str | Path | np.ndarray, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Giải mã đường dẫn âm thanh (chỉ đọc) hoặc chuẩn hóa mảng `numpy` về 1D `float32` mono."""
    if isinstance(source, np.ndarray):
        arr = np.array(source, dtype=np.float32, copy=True)
        if arr.ndim == 0:
            arr = arr.reshape(1)
        elif arr.ndim >= 2:
            if arr.shape[0] <= 8 and arr.shape[0] < arr.shape[-1]:
                arr = arr.mean(axis=0, dtype=np.float32)
            else:
                arr = arr.mean(axis=-1, dtype=np.float32)
            arr = arr.reshape(-1)
        np.nan_to_num(arr, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
        return np.ascontiguousarray(arr, dtype=np.float32)

    import av

    from app.ai.audio_safe import safe_open_audio

    av_errors = _av_errors(av)
    chunks: list[np.ndarray] = []
    with safe_open_audio(source) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            return np.empty(0, dtype=np.float32)
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=sample_rate)
        try:
            for packet in container.demux(stream):
                if packet.dts is None:
                    continue
                try:
                    for frame in packet.decode():
                        for rf in resampler.resample(frame):
                            flat = np.asarray(rf.to_ndarray(), dtype=np.float32).reshape(-1)
                            if flat.size > 0:
                                chunks.append(flat)
                except av_errors as e:
                    log.warning("Gói âm thanh lỗi ở cuối %s (giữ phần đã đọc trong RAM): %s", source, e)
                    break
        except av_errors as e:
            log.warning("File %s bị cụt đuôi khi giải mã RAM (giữ phần đã đọc): %s", source, e)

        try:
            for rf in resampler.resample(None):
                flat = np.asarray(rf.to_ndarray(), dtype=np.float32).reshape(-1)
                if flat.size > 0:
                    chunks.append(flat)
        except av_errors:
            pass

    if not chunks:
        return np.empty(0, dtype=np.float32)
    out = np.concatenate(chunks).astype(np.float32, copy=False)
    np.nan_to_num(out, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    return np.ascontiguousarray(out, dtype=np.float32)


def _soft_clip(samples: np.ndarray, knee: float = SOFT_CLIP_KNEE, limit: float = SOFT_CLIP_LIMIT) -> np.ndarray:
    """Nén biên độ mượt liên tục bậc C1 bằng `np.tanh` trên ngưỡng `knee`, kẹp chặt trong `[-limit, limit]`."""
    if samples.size == 0:
        return samples
    abs_x = np.abs(samples)
    if not np.any(abs_x > knee):
        return samples
    headroom = max(limit - knee, 1e-4)
    excess = np.maximum(abs_x - knee, 0.0)
    compressed = knee + headroom * np.tanh(excess / headroom)
    out = np.where(abs_x > knee, np.sign(samples) * compressed, samples)
    return np.clip(out, -limit, limit).astype(np.float32, copy=False)


def _ola_fft_filter(samples: np.ndarray, gain_fn, sample_rate: int) -> np.ndarray:
    """Lọc tần số pha không (zero-phase) bằng tích chập tuyến tính Overlap-Add FFT theo lô (RAM O(1)).

    Cửa sổ Hann tuần hoàn `win_len=4096` với bước nhảy `hop=2048` tạo phân hoạch đơn vị chính xác
    (`w[n] + w[n + 2048] == 1.0`), đệm không lên `n_fft=8192` để tránh hoàn toàn hiện tượng cuộn vòng.
    """
    n = samples.size
    if n == 0:
        return samples.astype(np.float32, copy=True)

    win_len = 4096
    hop = win_len // 2
    n_fft = 8192

    idx = np.arange(win_len, dtype=np.float64)
    hann = 0.5 * (1.0 - np.cos(2.0 * np.pi * idx / win_len))

    pad_left = hop
    rem = (n + pad_left) % hop
    pad_right = hop + (0 if rem == 0 else (hop - rem))
    pad_mode = "reflect" if n > max(pad_left, pad_right) else "edge"
    xp = np.pad(samples.astype(np.float64), (pad_left, pad_right), mode=pad_mode)

    n_frames = (xp.size - win_len) // hop + 1
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
    gain = np.asarray(gain_fn(freqs), dtype=np.float64)

    out = np.zeros(xp.size + (n_fft - win_len), dtype=np.float64)
    batch_size = 256  # ~32 giây mỗi lô → đỉnh RAM tạm luôn rất nhỏ dù file dài hàng giờ
    frame_arange = np.arange(win_len)
    for start_f in range(0, n_frames, batch_size):
        end_f = min(n_frames, start_f + batch_size)
        offsets = (np.arange(start_f, end_f)[:, None] * hop) + frame_arange[None, :]
        frames = xp[offsets] * hann[None, :]
        specs = np.fft.rfft(frames, n=n_fft, axis=1)
        specs *= gain[None, :]
        filtered_frames = np.fft.irfft(specs, n=n_fft, axis=1)
        for k, f_idx in enumerate(range(start_f, end_f)):
            pos = f_idx * hop
            out[pos : pos + n_fft] += filtered_frames[k]

    return out[pad_left : pad_left + n].astype(np.float32)


def _highpass_filter(samples: np.ndarray, sample_rate: int, cutoff_hz: float = HPF_CUTOFF_HZ) -> np.ndarray:
    """Cắt bỏ thành phần một chiều (DC), tiếng ù điện 50 Hz và ù nền trầm `< 80 Hz`.

    Đáp ứng cosin nâng pha không (zero-phase): triệt tiêu hoàn toàn `<= 50 Hz`, chuyển tiếp mượt
    qua điểm `-3 dB` quanh `~78–80 Hz` và giữ nguyên `100%` biên độ giọng nói từ `>= 95 Hz`.
    """
    if samples.size == 0:
        return samples
    centered = (samples.astype(np.float64) - float(np.mean(samples, dtype=np.float64))).astype(np.float32)
    if sample_rate <= int(cutoff_hz * 2.5):
        return centered

    stop_hz = max(20.0, cutoff_hz * 0.625)  # 50 Hz khi cutoff = 80 Hz
    pass_hz = cutoff_hz * 1.2  # 96 Hz khi cutoff = 80 Hz

    def hp_response(freqs: np.ndarray) -> np.ndarray:
        h = np.zeros_like(freqs, dtype=np.float64)
        trans = (freqs > stop_hz) & (freqs < pass_hz)
        h[trans] = 0.5 * (1.0 - np.cos(np.pi * (freqs[trans] - stop_hz) / (pass_hz - stop_hz)))
        h[freqs >= pass_hz] = 1.0
        return h

    return _ola_fft_filter(centered, hp_response, sample_rate)


def _compute_frame_rms(samples: np.ndarray, frame_len: int) -> np.ndarray:
    """Tính RMS từng khung `frame_len` mẫu (20 ms) bằng phép toán vector hóa `numpy`."""
    n = samples.size
    if n == 0:
        return np.empty(0, dtype=np.float64)
    full_count = n // frame_len
    parts: list[np.ndarray] = []
    if full_count > 0:
        head = samples[: full_count * frame_len].astype(np.float64).reshape(full_count, frame_len)
        parts.append(np.sqrt(np.mean(head * head, axis=1)))
    if n % frame_len != 0:
        tail = samples[full_count * frame_len :].astype(np.float64)
        parts.append(np.array([ float(np.sqrt(np.mean(tail * tail))) ], dtype=np.float64))
    return np.concatenate(parts) if len(parts) > 1 else parts[0]


def _active_speech_level(frame_rms: np.ndarray, min_active_frames: int = MIN_ACTIVE_FRAMES) -> float:
    """Đo mức RMS đại diện (`p95`) CHỈ trên các khung vượt ngưỡng im lặng (`>= SILENCE_P95_THRESHOLD`).

    Tránh lỗi người chỉ phát biểu < 5% buổi họp dài (vd. 2 phút / 60 phút) có phân vị `p95` toàn
    file rơi vào khoảng im lặng, đồng thời vẫn trả `0.0` cho track tắt mic hoặc chỉ có 1–2 khung
    lách tách thoáng qua.
    """
    if frame_rms.size == 0:
        return 0.0
    active = frame_rms[frame_rms >= SILENCE_P95_THRESHOLD]
    if active.size == 0:
        return 0.0
    if active.size < min_active_frames and active.size / frame_rms.size < 0.05:
        return 0.0
    return float(np.percentile(active, 95))


def _noise_gate_and_agc(
    samples: np.ndarray,
    sample_rate: int,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Cổng chặn nhiễu + AGC theo mức giọng trên các khung có tiếng nói + Soft Limiter `[-0.98, 0.98]`.

    Trả về `(mảng_đã_xử_lý, frame_rms_sau_agc, speech_rms_sau_agc)`.
    """
    if samples.size == 0:
        return samples, np.empty(0, dtype=np.float64), 0.0

    frame_len = max(1, int(round(FRAME_MS * sample_rate / 1000.0)))
    rms = _compute_frame_rms(samples, frame_len)
    speech_rms = _active_speech_level(rms)

    # Track tắt mic / im lặng (không có đủ khung vượt ngưỡng tiếng nói): giữ nguyên KHÔNG khuếch đại!
    if speech_rms < SILENCE_P95_THRESHOLD:
        clipped = _soft_clip(samples)
        return clipped, rms, speech_rms

    # Track đã đủ lớn: không cần kích thêm, chỉ bảo vệ biên chống rè
    if speech_rms >= TARGET_SPEECH_P95:
        clipped = _soft_clip(samples)
        rms_out = _compute_frame_rms(clipped, frame_len)
        return clipped, rms_out, _active_speech_level(rms_out)

    speech_gain = min(TARGET_SPEECH_P95 / speech_rms, MAX_AGC_GAIN)
    p10 = float(np.percentile(rms, 10))

    # Ngưỡng mở cổng nhiễu: thích nghi theo nền `p10` nhưng luôn thấp hơn `0.35 * speech_rms`
    # → vừa đóng nhẹ các khoảng nghỉ chỉ có tiếng xì nền, vừa mở 100% cho tín hiệu nói liên tục.
    gate_open = max(0.0012, min(p10 * 2.5, speech_rms * 0.35))
    gate_floor = gate_open * 0.5

    if rms.size == 1 or p10 >= gate_open:
        # Tín hiệu liên tục không có khoảng nghỉ nhiễu nền → khuếch đại đồng nhất
        boosted = _soft_clip(samples * np.float32(speech_gain))
    else:
        ratio = np.clip((rms - gate_floor) / max(gate_open - gate_floor, 1e-7), 0.0, 1.0)
        # Đường cong chuyển tiếp cosin mượt từ GATE_FLOOR_GAIN lên speech_gain
        smooth_ratio = 0.5 * (1.0 - np.cos(np.pi * ratio))
        frame_gains = GATE_FLOOR_GAIN + (speech_gain - GATE_FLOOR_GAIN) * smooth_ratio

        # Giữ sườn nhả (release hold ~60 ms) để không cắt cụt phụ âm cuối từ tiếng Việt
        for _ in range(3):
            prev = np.concatenate(([frame_gains[0]], frame_gains[:-1] * 0.85))
            frame_gains = np.maximum(frame_gains, prev)
        if frame_gains.size >= 3:
            padded_g = np.pad(frame_gains, (1, 1), mode="edge")
            frame_gains = 0.2 * padded_g[:-2] + 0.6 * padded_g[1:-1] + 0.2 * padded_g[2:]

        centers = np.minimum(
            np.arange(frame_gains.size, dtype=np.float64) * frame_len + (frame_len * 0.5),
            float(samples.size - 1),
        )
        sample_gains = np.interp(np.arange(samples.size, dtype=np.float64), centers, frame_gains).astype(np.float32)
        boosted = _soft_clip(samples * sample_gains)

    rms_out = _compute_frame_rms(boosted, frame_len)
    return boosted, rms_out, _active_speech_level(rms_out)


def _boost_muffled_highs(samples: np.ndarray, p95_rms: float, sample_rate: int) -> np.ndarray:
    """Bù nhẹ dải phụ âm `1.2–4.5 kHz` (`+5.5 dB`) CHỈ KHI tín hiệu tiếng nói bị đục bất thường."""
    if samples.size < 512 or sample_rate < 8000:
        return samples

    # Đo tỷ lệ năng lượng dải cao (> 1.5 kHz) trên các khung 32 ms (512 mẫu) có tiếng nói
    win = 512
    n_frames = samples.size // win
    if n_frames == 0:
        return samples

    frames = samples[: n_frames * win].astype(np.float64).reshape(n_frames, win)
    f_rms = np.sqrt(np.mean(frames * frames, axis=1))
    # Không phụ thuộc duy nhất vào `p95_rms` toàn cục (người nói < 5% thời lượng có global p95 ≈ 0)
    speech_rms = max(float(p95_rms or 0.0), _active_speech_level(f_rms, min_active_frames=3))
    if speech_rms < SILENCE_P95_THRESHOLD:
        return samples
    active = frames[f_rms >= max(SILENCE_P95_THRESHOLD, 0.25 * speech_rms)]
    if active.shape[0] == 0:
        return samples

    # Xử lý tối đa 2000 khung đại diện để đo phổ tức thời ngay cả với file họp nhiều giờ
    if active.shape[0] > 2000:
        step = max(1, active.shape[0] // 2000)
        active = active[::step]

    hann = 0.5 * (1.0 - np.cos(2.0 * np.pi * np.arange(win, dtype=np.float64) / win))
    specs = np.fft.rfft(active * hann[None, :], n=win, axis=1)
    mean_power = np.mean(specs.real * specs.real + specs.imag * specs.imag, axis=0)
    freqs = np.fft.rfftfreq(win, d=1.0 / sample_rate)

    speech_band = freqs >= HPF_CUTOFF_HZ
    total_energy = float(np.sum(mean_power[speech_band]))
    if total_energy <= 1e-12:
        return samples

    hf_energy = float(np.sum(mean_power[freqs > 1500.0]))
    hf_ratio = hf_energy / total_energy
    if hf_ratio >= MUFFLED_HF_RATIO_THRESHOLD:
        return samples  # File đã đủ sáng tiếng → giữ nguyên tự nhiên

    peak_gain = float(10.0 ** (HIGH_SHELF_BOOST_DB / 20.0))

    def shelf_response(f: np.ndarray) -> np.ndarray:
        g = np.ones_like(f, dtype=np.float64)
        # Sườn lên mượt 950 Hz → 1200 Hz
        up = (f > 950.0) & (f < 1200.0)
        g[up] = 1.0 + (peak_gain - 1.0) * 0.5 * (1.0 - np.cos(np.pi * (f[up] - 950.0) / 250.0))
        # Đỉnh bù phụ âm 1.2 kHz – 4.5 kHz
        flat = (f >= 1200.0) & (f <= 4500.0)
        g[flat] = peak_gain
        # Sườn hạ mượt 4500 Hz → 5500 Hz (tránh kích nhiễu lượng tử codec Bluetooth trên 5.5 kHz)
        down = (f > 4500.0) & (f < 5500.0)
        g[down] = 1.0 + (peak_gain - 1.0) * 0.5 * (1.0 + np.cos(np.pi * (f[down] - 4500.0) / 1000.0))
        return g

    boosted = _ola_fft_filter(samples, shelf_response, sample_rate)
    return _soft_clip(boosted)


def preprocess_audio_for_stt(
    source: str | Path | np.ndarray,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Giải mã và tiền xử lý âm thanh hoàn toàn trong RAM sang mảng `float32` mono `sample_rate` Hz.

    Quy trình 4 bước trong bộ nhớ (không chạm vào file gốc trên đĩa):
      1. Giải mã bằng PyAV (`format="fltp"`, `layout="mono"`, `rate=sample_rate`) hoặc sao chép mảng `numpy`.
      2. Lọc thông cao `~80 Hz` cắt DC và ù trầm nền.
      3. Cổng chặn nhiễu + AGC đưa giọng nói nhỏ (`p95 >= 0.0015`) về `~0.18` (giữ nguyên nếu im lặng),
         kèm bộ giới hạn mềm `np.tanh` trong `[-0.98, 0.98]`.
      4. Bù nhẹ `+5.5 dB` dải `1.2–4.5 kHz` nếu phát hiện tín hiệu tiếng nói bị đục (`E(>1.5kHz) < 3%`).
    """
    samples = _decode_to_mono_float32(source, sample_rate=sample_rate)
    if samples.size == 0:
        return samples

    filtered = _highpass_filter(samples, sample_rate=sample_rate, cutoff_hz=HPF_CUTOFF_HZ)
    leveled, _, p95_after = _noise_gate_and_agc(filtered, sample_rate=sample_rate)
    enhanced = _boost_muffled_highs(leveled, p95_rms=p95_after, sample_rate=sample_rate)
    return np.ascontiguousarray(enhanced, dtype=np.float32)
