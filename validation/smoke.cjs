// Only the vendored emulator runs. Stdin holds the cartridge as bytes.
const fs = require('node:fs')
const init = require('./vendor/binjgb.js')
globalThis.emulator = { serialCallback() {} }
console.log = console.warn = console.error = () => {}

async function boot() {
  const wasmBinary = fs.readFileSync(__dirname + '/vendor/binjgb.wasm')
  const core = await init({ wasmBinary })
  const chunks = []
  for await (const chunk of process.stdin) chunks.push(chunk)
  const rom = Buffer.concat(chunks)
  const ptr = core._malloc(rom.length)
  if (!ptr) throw Error()
  core.HEAPU8.set(rom, ptr)
  const gb = core._emulator_new_simple(ptr, rom.length, 48000, 1024, 0)
  if (!gb) throw Error()
  const pad = core._joypad_new()
  core._emulator_set_default_joypad_callback(gb, pad)
  const video = core._get_frame_buffer_ptr(gb)
  const keys = ['start', 'A', 'right', 'up', 'B', 'left', 'down', 'select']
  let target = core._emulator_get_ticks_f64(gb)
  let frames = 0, initial, changed = false
  for (let step = 0; step < 600; step++) {
    if (step % 30 === 0) {
      const active = step >= 120 && step % 60 === 0 ? keys[(step - 120) / 60] : null
      for (const key of keys) core['_set_joyp_' + key](gb, Number(key === active))
    }
    target += 70224
    for (let count = 0; ; count++) {
      const event = core._emulator_run_until_f64(gb, target)
      if (count >= 32 || !(event & 7) || event & ~7) throw Error()
      if (event & 1) {
        frames++
        if (step >= 120 && !changed) {
          const view = Buffer.from(core.HEAPU8.buffer, video, 160 * 144 * 4)
          if (!initial) initial = Buffer.from(view)
          else changed = !view.equals(initial)
        }
      }
      if (event & 4) break
    }
  }
  process.stdout.write(frames === 0 ? 'no-video' : changed ? 'pass' : 'static')
}
boot().catch(() => { process.exitCode = 1 })
