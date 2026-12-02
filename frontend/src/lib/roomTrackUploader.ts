import axios from 'axios'
import { finishRoomTrack, uploadTrackChunk } from '../api/endpoints'
import { useAuth } from '../stores/auth'
import { useCall } from '../stores/call'
import {
  addChunk,
  deleteChunks,
  deleteTrackMeta,
  getChunks,
  listTrackMetas,
  saveTrackMeta,
  trackRecordingId,
  type RoomTrackMeta,
} from './recordingStore'

/**
 * Gửi ghi âm của MÌNH trong phòng Online Meeting lên máy chủ, TỪNG KHÚC, ngay trong lúc họp.
 *
 * Vì sao gửi dần chứ không đợi họp xong mới gửi cả file?
 *   - Họp xong là máy chủ có gần đủ ghi âm của mọi người → nhận dạng được ngay.
 *   - Ai đó đóng tab đột ngột thì chỉ mất vài giây cuối, không mất cả buổi.
 *
 * Bảo đảm không mất, không trùng, không lộn thứ tự:
 *   - Mỗi khúc có số thứ tự (seq). Gửi LẦN LƯỢT: khúc trước được máy chủ nhận rồi mới gửi khúc sau.
 *   - Khúc nào cũng được lưu vào IndexedDB trước khi gửi; máy chủ nhận xong mới xóa.
 *   - Mất mạng → thử lại sau 1, 2, 4… tối đa 15 giây. Máy chủ bỏ qua khúc gửi trùng (idempotent).
 *   - Đóng tab giữa chừng → lần sau mở web, `resumePendingTracks()` gửi nốt phần còn lại.
 */
export class TrackUploader {
  private chunks = new Map<number, Blob>() // các khúc chưa được máy chủ nhận
  private nextSeq: number // số thứ tự cho khúc mới ghi
  private pumping = false
  private stopped = false
  private finished = false
  private resolveDone!: () => void
  /** Xong khi máy chủ đã nhận hết và đã được báo "gửi xong" (hoặc tạm dừng khi hết phiên / đổi tài khoản). */
  readonly done: Promise<void>

  private meta: RoomTrackMeta

  constructor(meta: RoomTrackMeta, restored: { seq: number; data: Blob }[] = []) {
    this.meta = meta
    for (const c of restored) if (c.seq >= meta.acked) this.chunks.set(c.seq, c.data)
    this.nextSeq = Math.max(meta.acked, ...restored.map((c) => c.seq + 1))
    this.done = new Promise((resolve) => (this.resolveDone = resolve))
    active.set(meta.trackId, this)
    void saveTrackMeta(meta).catch(() => {})
  }

  get trackId(): number {
    return this.meta.trackId
  }

  /** Số khúc còn chờ gửi. */
  get pending(): number {
    return this.chunks.size
  }

  /** Thêm một khúc vừa ghi. */
  push(data: Blob): void {
    if (this.meta.closed || this.finished || data.size === 0) return
    const seq = this.nextSeq++
    this.chunks.set(seq, data)
    void addChunk(trackRecordingId(this.meta.trackId), seq, data).catch(() => {}) // bản dự phòng nếu tab bị đóng
    void this.pump()
  }

  /** Đã ngừng ghi: gửi hết phần còn lại rồi báo máy chủ "xong". */
  close(): Promise<void> {
    if (!this.finished && !this.meta.closed) {
      this.meta.closed = true
      void saveTrackMeta(this.meta).catch(() => {})
    }
    void this.pump()
    return this.done
  }

  /** Xong hẳn → dừng gửi và XÓA bản ghi tạm khỏi IndexedDB. */
  private finishLocal(): void {
    this.stopped = true
    this.finished = true
    active.delete(this.meta.trackId)
    void deleteTrackMeta(this.meta.trackId).catch(() => {})
    this.resolveDone()
  }

  /** Tạm dừng (hết phiên 401, đăng xuất, hoặc khác tài khoản) → dừng gửi nhưng GIỮ NGUYÊN dữ liệu trong IndexedDB. */
  private suspendLocal(): void {
    this.stopped = true
    active.delete(this.meta.trackId)
    this.resolveDone()
  }

  /** Phiên đăng nhập hiện tại có được phép gửi track này không. */
  private canUploadNow(): boolean {
    const { token, user } = useAuth.getState()
    if (!token) return false
    const currentUid = user?.id
    if (this.meta.userId != null && currentUid != null && currentUid !== this.meta.userId) return false
    return true
  }

  /** Chỉ chắc chắn track là của tài khoản đang đăng nhập khi `meta.userId` trùng khớp với `user.id`. */
  private isConfirmedOwner(): boolean {
    const { token, user } = useAuth.getState()
    return Boolean(token) && this.meta.userId != null && user?.id === this.meta.userId
  }

  private async pump(): Promise<void> {
    if (this.pumping || this.stopped) return
    this.pumping = true
    let attempt = 0
    try {
      while (!this.stopped) {
        if (!this.canUploadNow()) {
          this.suspendLocal()
          return
        }
        const seq = this.meta.acked
        const chunk = this.chunks.get(seq)
        try {
          if (chunk) {
            const res = await uploadTrackChunk(this.meta.trackId, seq, chunk)
            await this.ack(res.next_seq)
          } else if (this.meta.closed) {
            if (seq >= this.nextSeq) {
              await finishRoomTrack(this.meta.trackId)
              this.finishLocal()
              return
            }
            // IndexedDB bị hụt khúc ở giữa (`seq < nextSeq` nhưng không có chunk) → chốt phần máy chủ đã nhận để không kẹt vĩnh viễn
            try {
              await finishRoomTrack(this.meta.trackId)
            } catch (finishErr) {
              const finishStatus = axios.isAxiosError(finishErr) ? finishErr.response?.status : undefined
              if (finishStatus === 401) {
                this.suspendLocal()
                return
              }
              if (finishStatus === 404) {
                if (this.isConfirmedOwner()) this.finishLocal()
                else this.suspendLocal()
                return
              }
              if (finishStatus !== 409 && finishStatus !== 410) {
                throw finishErr
              }
            }
            this.finishLocal()
            return
          } else {
            return // chưa có khúc mới → chờ lần push() kế tiếp
          }
          attempt = 0
        } catch (err) {
          const status = axios.isAxiosError(err) ? err.response?.status : undefined
          const expected = axios.isAxiosError(err) ? (err.response?.data?.detail?.expected_seq as number | undefined) : undefined
          if (status === 409 && typeof expected === 'number') {
            await this.ack(expected) // máy chủ đang chờ khúc khác (vd. đã nhận rồi nhưng mình chưa kịp biết)
            if (!this.chunks.has(expected) && expected < this.nextSeq) {
              if (this.meta.closed) continue // vòng sau sẽ gọi finishRoomTrack rồi dọn
              this.finishLocal() // khúc máy chủ cần không còn ở đây, không cứu được → dừng, giữ phần máy chủ đã có
              return
            }
            continue
          }
          // Chỉ lỗi TẠM THỜI (mất mạng, máy chủ lỗi 5xx, 408, 429) mới thử lại. Mọi lỗi 4xx khác gửi lại bao nhiêu
          // lần cũng vậy → dừng (trước 02/12 lỗi nào chưa được liệt kê thì cứ 15 giây thử lại mãi, hộp "Rời trang?" luôn bật).
          const transient = status === undefined || status >= 500 || status === 408 || status === 429
          if (!transient) {
            if (status === 401 || ((status === 403 || status === 404) && !this.isConfirmedOwner())) {
              // Hết phiên đăng nhập, hoặc chưa chắc track là của tài khoản đang đăng nhập → GIỮ NGUYÊN ghi âm
              // trong IndexedDB để gửi tiếp khi đăng nhập lại đúng tài khoản
              this.suspendLocal()
            } else if (status === 400 || status === 403 || status === 404 || status === 409 || status === 413) {
              // 400 khúc hỏng · 403 đã bị xóa khỏi nhóm · 404 track đã bị xóa · 409 (không kèm expected_seq) máy chủ
              // đã chốt · 413 quá lớn → không bao giờ gửi được: dừng, xóa ghi âm tạm, giữ phần máy chủ đã nhận
              this.finishLocal()
              if (status === 403) {
                useCall
                  .getState()
                  .setUploadDropped(
                    'Bạn không còn ở trong nhóm nên phần ghi âm phòng họp còn lại không gửi được nữa và đã được xóa khỏi trình duyệt.',
                  )
              }
            } else {
              this.suspendLocal() // lỗi 4xx lạ: dừng nhưng GIỮ ghi âm, lần mở web sau sẽ thử gửi tiếp
            }
            return
          }
          // Mất mạng hoặc máy chủ lỗi tạm thời → chờ rồi thử lại, KHÔNG bỏ khúc nào
          attempt += 1
          await new Promise((r) => setTimeout(r, Math.min(1000 * 2 ** (attempt - 1), 15000)))
        }
      }
    } finally {
      this.pumping = false
    }
  }

  private async ack(nextSeq: number): Promise<void> {
    for (const s of [...this.chunks.keys()]) if (s < nextSeq) this.chunks.delete(s)
    this.meta.acked = nextSeq
    try {
      // Lưu `acked = nextSeq` vào IndexedDB TRƯỚC khi xóa khúc cũ để đóng tab đột ngột không làm hụt khúc
      await saveTrackMeta({ ...this.meta })
      await deleteChunks(trackRecordingId(this.meta.trackId), nextSeq - 1)
    } catch {
      // Lỗi IndexedDB (vd. chế độ riêng tư) không làm ngắt luồng gửi đang chạy trong bộ nhớ
    }
  }
}

/** Các track đang được gửi trong tab này (để không gửi trùng khi "gửi nốt"). */
const active = new Map<number, TrackUploader>()

/** Số `MediaRecorder` đang chạy hoặc chưa xả xong khúc cuối (0–5s) trong tab này. */
let activeRecorders = 0

/** Đánh dấu `MediaRecorder` đang thu / đã xả xong khúc cuối để cảnh báo rời phòng & đóng tab không bị sót. */
export function setActiveRecorder(running: boolean): void {
  activeRecorders = Math.max(0, activeRecorders + (running ? 1 : -1))
}

/** Có `MediaRecorder` phòng họp đang thu / đang xả khúc cuối hay không. */
export function isRecordingActive(): boolean {
  return activeRecorders > 0
}

/** Còn ghi âm đang thu hoặc chưa gửi xong (kể cả lúc đang chờ `finishRoomTrack`) hay không. */
export function hasUnsentAudio(): boolean {
  return active.size > 0 || activeRecorders > 0
}

/**
 * Gửi nốt ghi âm còn dở từ lần trước (tab bị đóng, rớt mạng lâu, đăng nhập lại sau khi hết phiên).
 * Chỉ xử lý các bản ghi của tài khoản hiện tại; bỏ qua bản ghi thuộc tài khoản khác để không xóa nhầm.
 */
export async function resumePendingTracks(currentUserId?: number): Promise<void> {
  const { token, user } = useAuth.getState()
  const uid = currentUserId ?? user?.id
  if (!token || uid == null) return
  let metas: RoomTrackMeta[]
  try {
    metas = await listTrackMetas()
  } catch {
    return // trình duyệt không cho dùng IndexedDB (chế độ riêng tư…)
  }
  for (const meta of metas) {
    if (meta.userId != null && meta.userId !== uid) continue
    if (active.has(meta.trackId)) continue
    const restored = await getChunks(trackRecordingId(meta.trackId))
    const authNow = useAuth.getState()
    if (!authNow.token || (authNow.user != null && authNow.user.id !== uid)) return
    if (active.has(meta.trackId)) continue
    void new TrackUploader({ ...meta, closed: true }, restored).close()
  }
}
