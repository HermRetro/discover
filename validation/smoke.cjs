// Only the vendored emulator runs. Stdin holds the cartridge as bytes.
const fs = require('node:fs')
const MAX_ROM = 8 << 20
const init = require('./vendor/binjgb.js')
globalThis.emulator = { serialCallback() {} }
console.log = console.warn = console.error = () => {}

async function boot() {
  const wasmBinary = fs.readFileSync(__dirname + '/vendor/binjgb.wasm')
  const core = await init({ wasmBinary })
  const chunks = []
  let size = 0
  for await (const chunk of process.stdin) {
    size += chunk.length
    if (size > MAX_ROM) throw Error()
    chunks.push(chunk)
  }
  if (size < 32768) throw Error()
  const rom = Buffer.concat(chunks)
  const ptr = core._malloc(rom.length)
  if (!ptr) throw Error()
  core.HEAPU8.set(rom, ptr)
  const gb = core._emulator_new_simple(ptr, rom.length, 48000, 1024, 0)
  if (!gb) throw Error()
  const pad = core._joypad_new()
  if (!pad) throw Error()
  core._emulator_set_default_joypad_callback(gb, pad)
  const video = core._get_frame_buffer_ptr(gb)
  const keys = ['start', 'A', 'right', 'up', 'start', 'A', 'left', 'B']
  let target = core._emulator_get_ticks_f64(gb)
  if (!video || core._get_frame_buffer_size() !== 160 * 144 * 4) throw Error()
  let previous, changes = 0, next = 59
  for (let step = 0; step < 600; step++) {
    if (step % 30 === 0) {
      const active = step >= 120 && step % 60 === 0 ? keys[(step - 120) / 60] : null
      for (const key of keys) core['_set_joyp_' + key](gb, Number(key === active))
    }
    target += 70224
    for (let count = 0; ; count++) {
      const event = core._emulator_run_until_f64(gb, target)
      if (event & 16) {
        process.stdout.write('invalid')
        return
      }
      if (count >= 32 || !(event & 7) || event & ~7) throw Error()
      if (event & 1 && step >= next && changes < 2) {
        next = step + 90
        const pixels = new Uint32Array(core.HEAPU8.buffer, video, 160 * 144)
        // Blinking solid colours are not evidence of a working picture.
        if (pixels.some(pixel => pixel !== pixels[0])) {
          const view = Buffer.from(pixels.buffer, video, pixels.byteLength)
          if (previous && !view.equals(previous)) changes++
          previous = Buffer.from(view)
        }
      }
      if (event & 4) break
    }
    if (!(core._emulator_get_ticks_f64(gb) >= target)) throw Error()
  }
  process.stdout.write(!previous ? 'no-video' : changes >= 2 ? 'pass' : changes ? 'limited' : 'static')
}
boot().catch(() => { process.exitCode = 1 })
