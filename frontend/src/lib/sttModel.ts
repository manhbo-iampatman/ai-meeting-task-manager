/**
 * Đổi tên mô hình nhận dạng giọng nói (backend lưu dạng kỹ thuật) sang chữ dễ đọc cho trang cuộc họp.
 *   "elevenlabs/scribe_v3"                                   → ElevenLabs Scribe v3 · đám mây
 *   "gemini-3.5-transcribe"                                  → Gemini 3.5 Transcribe · đám mây
 *   "faster-whisper/large-v3"                                → Whisper large-v3 · trên máy
 *   "faster-whisper/large-v3 (dự phòng: elevenlabs/scribe_v3 lỗi)" → Whisper… + cảnh báo dự phòng
 */
export type SttModelInfo = { label: string; where: 'đám mây' | 'trên máy' | null; fallbackFrom: string | null }

function prettyName(raw: string): { label: string; where: SttModelInfo['where'] } {
  const name = raw.trim()
  if (name.startsWith('elevenlabs/')) {
    const id = name.slice('elevenlabs/'.length) // scribe_v3
    const m = id.match(/^scribe_v(\d+)/i)
    return { label: m ? `ElevenLabs Scribe v${m[1]}` : `ElevenLabs ${id}`, where: 'đám mây' }
  }
  if (name.startsWith('gemini')) {
    const label = name
      .replace(/^gemini-/, 'Gemini ')
      .replace(/-transcribe/, ' Transcribe')
      .replace(/-preview$/, ' (preview)')
    return { label, where: 'đám mây' }
  }
  if (name.startsWith('faster-whisper/')) {
    return { label: `Whisper ${name.slice('faster-whisper/'.length)}`, where: 'trên máy' }
  }
  return { label: name, where: null }
}

export function describeSttModel(raw: string): SttModelInfo {
  const m = raw.match(/^(.*?)\s*\(dự phòng:\s*(.+?)\s*lỗi\)\s*$/)
  if (m) {
    const main = prettyName(m[1])
    return { ...main, fallbackFrom: prettyName(m[2]).label }
  }
  return { ...prettyName(raw), fallbackFrom: null }
}
