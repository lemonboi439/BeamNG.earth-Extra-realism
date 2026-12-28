<template>
  <!-- Map Builder / Pregen (EarthPregen.vue; Lua: settings.lua uiPregen* -> core.lua -> server pregen.py): the
       world map with the geotile grid over it (built tiles green, selected tiles orange, fixed-map tiles blue),
       left-drag a square to select its tiles (the server keeps only the connected clump), Pregen builds the missing
       road geotiles into the revisit cache (a saved "world" area), Build fixed map writes and activates a fixed-map
       pack; Add to fixed map expands the active pack with another clump. -->
  <div class="earth-pregen" @contextmenu.prevent>
    <div class="pregen-head">
      <div class="pregen-title">Map Builder</div>
      <div class="pregen-legend">
        <span class="lg built"><i></i>Built</span>
        <span class="lg sel"><i></i>Selected</span>
        <span class="lg pack"><i></i>Fixed map</span>
      </div>
      <div class="pregen-head-actions">
        <BngButton :accent="baseLayer === 'sat' ? ACCENTS.main : ACCENTS.outlined" @click="baseLayer = 'sat'">Satellite</BngButton>
        <BngButton :accent="baseLayer === 'map' ? ACCENTS.main : ACCENTS.outlined" @click="baseLayer = 'map'">Map</BngButton>
      </div>
    </div>

    <div class="pregen-body">
      <div
        class="pregen-map"
        ref="mapEl"
        @mousedown="onDown"
        @wheel.prevent="onWheel"
        @dblclick.prevent="onDblClick"
      >
        <template v-for="L in tileLayers" :key="L.id">
          <img
            v-for="t in L.fallback"
            :key="L.id + t.key"
            class="map-tile"
            :src="t.src"
            :style="{ left: t.left + 'px', top: t.top + 'px', width: t.size + (L.overlay ? 0 : 1) + 'px', height: t.size + (L.overlay ? 0 : 1) + 'px' }"
            draggable="false"
          />
          <img
            v-for="t in L.tiles"
            :key="L.id + ':' + t.key"
            class="map-tile"
            :src="t.src"
            :style="{ left: t.left + 'px', top: t.top + 'px', width: t.size + (L.overlay ? 0 : 1) + 'px', height: t.size + (L.overlay ? 0 : 1) + 'px' }"
            draggable="false"
            @error="ev => ev.target && (ev.target.style.visibility = 'hidden')"
          />
        </template>
        <canvas ref="canvasEl" class="pregen-canvas" :width="w" :height="h" />
        <div v-if="dragRect" class="pregen-selrect" :style="dragRect" />
        <div class="pregen-hint">Left-drag: select square &nbsp;·&nbsp; Right-drag / Shift-drag: pan &nbsp;·&nbsp; Wheel: zoom</div>
        <div v-if="msg" class="pregen-toast">{{ msg }}</div>
      </div>

      <div class="pregen-side">
        <div v-if="!status.available" class="pregen-note is-warn">{{ status.reason || "Map Builder needs the companion server" }}</div>

        <label class="pregen-label">Map name</label>
        <input
          class="pregen-input"
          type="text"
          maxlength="60"
          v-model="name"
          placeholder="My fixed map"
          @focus="typing(true)"
          @blur="typing(false)"
          @keydown.stop
          @keyup.stop
        />

        <div class="pregen-line">
          <span>Selection: <b>{{ status.selectedCount || 0 }}</b> tiles</span>
          <BngButton :accent="ACCENTS.outlined" :disabled="busy || !status.selectedCount" @click="clearSelection">Clear</BngButton>
        </div>

        <div v-if="area" class="pregen-area">
          <div class="pregen-line">
            <span>Pregen: <b>{{ area.state }}</b> <template v-if="area.total">({{ area.done }}/{{ area.total }})</template></span>
            <span v-if="area.fast" class="pregen-badge">fast · game paused</span>
          </div>
          <div v-if="area.msg" class="pregen-note">{{ area.msg }}</div>
          <div class="pregen-progress" v-if="area.total">
            <div class="pregen-progress-fill" :style="{ width: Math.min(100, Math.round(100 * (area.done || 0) / area.total)) + '%' }" />
          </div>
        </div>

        <div class="pregen-actions">
          <BngButton :accent="ACCENTS.main" :disabled="busy || !status.selectedCount" @click="startPregen">
            {{ areaRunning ? "Restart pregen" : "Pregen selected" }}
          </BngButton>
          <BngButton v-if="areaRunning && area && !area.paused" :accent="ACCENTS.outlined" :disabled="busy" @click="cmdPregen('pause')">Pause</BngButton>
          <BngButton v-if="area && area.state === 'paused'" :accent="ACCENTS.outlined" :disabled="busy" @click="cmdPregen('resume')">Resume</BngButton>
          <BngButton v-if="area" :accent="ACCENTS.outlined" :disabled="busy" @click="cmdPregen('delete')">Delete pregen</BngButton>
        </div>

        <div class="pregen-actions">
          <BngButton :accent="ACCENTS.main" :disabled="busy || !status.selectedCount" @click="buildMap(false)">Build fixed map</BngButton>
          <BngButton v-if="status.pack" :accent="ACCENTS.outlined" :disabled="busy || !status.selectedCount" @click="buildMap(true)">Add to fixed map</BngButton>
        </div>

        <div v-if="error" class="pregen-note is-error">{{ error }}</div>

        <div class="pregen-packs">
          <div class="pregen-label">Fixed maps</div>
          <div v-if="!packs.length" class="pregen-note">No fixed maps yet: select a square, Pregen it, then Build fixed map.</div>
          <div v-for="p in packs" :key="p.id" class="pregen-pack" :class="{ active: p.active }">
            <div class="pregen-pack-info">
              <div class="pregen-pack-name">{{ p.name }} <span v-if="p.active" class="pregen-badge">active</span></div>
              <div class="pregen-pack-meta">{{ p.tiles }} tiles · {{ p.id }}</div>
            </div>
            <div class="pregen-pack-actions">
              <BngButton v-if="!p.active" :accent="ACCENTS.outlined" :disabled="busy" @click="packCmd(p.id, 'activate')">Use</BngButton>
              <BngButton :accent="ACCENTS.outlined" :disabled="busy" @click="packCmd(p.id, 'delete')">Delete</BngButton>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from "vue"
import { BngButton, ACCENTS } from "@/common/components/base"
import { engineLua, typing } from "./earthSettingsStore.js"
import * as mm from "./mapmath.js"

const Z = 17
const TILE_DIR = "/temp/beamngEarth/maptiles2/"
const NONE = new Set()

const mapEl = ref(null), canvasEl = ref(null)
const w = ref(960), h = ref(520)
const view = ref({ lat: 51.5, lon: -0.1, z: 15 })
const baseLayer = ref("map")
const name = ref("")
const msg = ref(""), error = ref(""), busy = ref(false)
const status = ref({ available: true, reason: "", selected: [], selectedCount: 0, area: null, pack: null, packs: [] })
const grid = ref(null)
const dragSel = ref(null)       // { sx, sy, start: {lat,lon}, end: {lat,lon}, moved }
const dragRect = ref(null)
let pan = null
let qSeq = 0, qTimer = null, qPoll = null, tileTimer = null, mounted = true

const area = computed(() => status.value.area || null)
const areaRunning = computed(() => !!area.value && !["done", "paused"].includes(area.value.state))
const packs = computed(() => Array.isArray(status.value.packs) ? status.value.packs : [])

// ---- map tiles (server/maptiles.py: the same files EarthMap.vue shows) ------------------------------
const readyTiles = ref({})
const readySet = layer => readyTiles.value[layer] || NONE
const activeLayers = computed(() => (baseLayer.value === "map" ? ["map", "labels"] : ["sat"]))
const wanted = computed(() => mm.visibleTiles(view.value.lat, view.value.lon, view.value.z, w.value, h.value))

function askMapTiles() {
  tileTimer = null
  const missing = []
  for (const t of mm.centreFirst(wanted.value, w.value, h.value)) {
    for (const L of activeLayers.value) {
      if (!readySet(L).has(`${t.z}/${t.x}/${t.y}`)) missing.push([t.z, t.x, t.y, L])
    }
  }
  if (missing.length) {
    const list = JSON.stringify(missing.slice(0, 128))
    engineLua(`beamngEarth_settings and beamngEarth_settings.mapTiles and beamngEarth_settings.mapTiles(jsonDecode('${list}')) or {}`, r => {
      if (!Array.isArray(r) || !r.length) return
      let next = null
      for (const k of r) {
        const i = k.indexOf("/")
        const L = k.slice(0, i), zxy = k.slice(i + 1)
        if (((next && next[L]) || readySet(L)).has(zxy)) continue
        if (!next) next = { ...readyTiles.value }
        if (!next[L] || next[L] === readyTiles.value[L]) next[L] = new Set(next[L] || [])
        next[L].add(zxy)
      }
      if (next) readyTiles.value = next
    })
  }
  if (mounted) tileTimer = setTimeout(askMapTiles, missing.length ? 300 : 1000)
}

const tileLayers = computed(() => activeLayers.value.map(L => {
  const ready = readySet(L)
  return {
    id: L,
    overlay: L === "labels",
    tiles: wanted.value.filter(t => ready.has(`${t.z}/${t.x}/${t.y}`))
      .map(t => ({ ...t, src: mm.tilePath(TILE_DIR, L, t.z, t.x, t.y) })),
    fallback: mm.fallbackTiles(wanted.value, ready).map(t => ({ ...t, src: mm.tilePath(TILE_DIR, L, t.z, t.x, t.y) })),
  }
}))
watch([wanted, activeLayers], () => { if (mounted) { clearTimeout(tileTimer); tileTimer = setTimeout(askMapTiles, 60) } })

// ---- the pregen grid view (server pregen.py) ---------------------------------------------------------
function viewTileRange() {
  const v = view.value
  const b = mm.viewBox(v.lat, v.lon, v.z, w.value, h.value, 0)      // [w, s, e, n]
  const n = 1 << Z
  let x0 = Math.floor((b[0] + 180) / 360 * n), x1 = Math.floor((b[2] + 180) / 360 * n)
  let y0 = Math.floor(mm.mercY(b[3]) * n), y1 = Math.floor(mm.mercY(b[1]) * n)
  const cap = 64
  if (x1 - x0 + 1 > cap) { const c = (x0 + x1) >> 1; x0 = c - cap / 2; x1 = x0 + cap - 1 }
  if (y1 - y0 + 1 > cap) { const c = (y0 + y1) >> 1; y0 = c - cap / 2; y1 = y0 + cap - 1 }
  x0 = Math.max(0, Math.min(n - 1, x0)); x1 = Math.max(0, Math.min(n - 1, x1))
  y0 = Math.max(0, Math.min(n - 1, y0)); y1 = Math.max(0, Math.min(n - 1, y1))
  return { x0, y0, x1, y1 }
}

function scheduleQuery(ms) {
  clearTimeout(qTimer)
  if (mounted) qTimer = setTimeout(askQuery, ms)
}

function applyStatus(res) {
  const s = status.value
  status.value = {
    ...s,
    ...res,
    selected: Array.isArray(res.selected) ? res.selected : (res.selected && typeof res.selected === "object" ? Object.values(res.selected) : s.selected),
    packs: Array.isArray(res.packs) ? res.packs : (res.packs && typeof res.packs === "object" ? Object.values(res.packs) : s.packs),
  }
}

function askQuery() {
  qTimer = null
  if (!mounted) return
  const seq = ++qSeq
  clearTimeout(qPoll)
  const b = viewTileRange()
  engineLua(`beamngEarth_settings and beamngEarth_settings.uiPregenQuery and beamngEarth_settings.uiPregenQuery(${b.x0}, ${b.y0}, ${b.x1}, ${b.y1}) or nil`, r => {
    if (seq !== qSeq || !mounted) return
    if (!r || r.error || !r.id) {
      if (r && r.error) { error.value = String(r.error); scheduleQuery(2000) }
      return
    }
    let tries = 0
    const poll = () => {
      if (seq !== qSeq || !mounted) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiPregenQueryResult and beamngEarth_settings.uiPregenQueryResult(${r.id}) or nil`, res => {
        if (seq !== qSeq || !mounted) return
        if (!res) {
          if (++tries < 50) qPoll = setTimeout(poll, 100)
          else scheduleQuery(2000)
          return
        }
        if (res.error) {
          error.value = String(res.error)
          scheduleQuery(2000)
          return
        }
        if (res.cells !== undefined) {
          grid.value = { z: res.z, x0: res.x0, y0: res.y0, w: res.w, h: res.h, cells: mm.b64Bytes(res.cells) }
        }
        applyStatus(res)
        const running = status.value.area && !["done", "paused"].includes(status.value.area.state)
        scheduleQuery(running ? 700 : 1600)
      })
    }
    qPoll = setTimeout(poll, 30)
  })
}

// ---- actions ----------------------------------------------------------------------------------------
function act(script, done) {
  if (busy.value) return
  error.value = ""
  busy.value = true
  engineLua(`beamngEarth_settings and beamngEarth_settings.${script} or nil`, r => {
    if (!r || r.error || !r.id) {
      busy.value = false
      error.value = (r && r.error) || "BeamNG.Earth is not loaded"
      return
    }
    let tries = 0
    const poll = () => {
      if (!mounted) return
      engineLua(`beamngEarth_settings and beamngEarth_settings.uiPregenResult and beamngEarth_settings.uiPregenResult(${r.id}) or nil`, res => {
        if (!res) {
          if (++tries < 120) { setTimeout(poll, 100); return }
          busy.value = false
          error.value = "The companion server did not answer"
          return
        }
        busy.value = false
        if (res.error) error.value = String(res.error)
        else {
          applyStatus(res)
          if (done) done(res)
        }
        scheduleQuery(200)
      })
    }
    setTimeout(poll, 40)
  })
}

function startPregen() {
  const n = String(name.value || "").replace(/'/g, "\\'")
  act(`uiPregenStart('${n}', true)`)
}
function cmdPregen(op) { act(`uiPregenCmd('${op}')`) }
function clearSelection() { act("uiPregenClear()") }
function buildMap(expand) {
  const n = String(name.value || "").replace(/'/g, "\\'")
  act(`uiPregenBuild('${n}', ${expand ? "true" : "false"})`)
}
function packCmd(id, op) { act(`uiPregenPack('${String(id).replace(/'/g, "\\'")}', '${op}')`) }

// ---- mouse: left-drag selects a square, right / shift-drag pans, wheel zooms ------------------------
function localXY(ev) {
  const r = mapEl.value.getBoundingClientRect()
  return { x: ev.clientX - r.left, y: ev.clientY - r.top }
}
function llAt(ev) {
  const p = localXY(ev), v = view.value
  return mm.fromScreen(p.x, p.y, v.lat, v.lon, v.z, w.value, h.value)
}
function onDown(ev) {
  if (ev.button === 2 || ev.button === 1 || ev.shiftKey) {
    pan = { x: ev.clientX, y: ev.clientY }
    window.addEventListener("mousemove", onPanMove)
    window.addEventListener("mouseup", onPanUp)
    return
  }
  if (ev.button !== 0) return
  const p = localXY(ev), ll = llAt(ev)
  dragSel.value = { sx: p.x, sy: p.y, start: ll, end: ll, moved: false }
  window.addEventListener("mousemove", onSelMove)
  window.addEventListener("mouseup", onSelUp)
}
function onSelMove(ev) {
  const d = dragSel.value
  if (!d) return
  const p = localXY(ev)
  d.end = llAt(ev)
  if (!d.moved && Math.hypot(p.x - d.sx, p.y - d.sy) >= 4) d.moved = true
  const a = mm.toScreen(d.start.lat, d.start.lon, view.value.lat, view.value.lon, view.value.z, w.value, h.value)
  const b = mm.toScreen(d.end.lat, d.end.lon, view.value.lat, view.value.lon, view.value.z, w.value, h.value)
  dragRect.value = {
    left: Math.min(a.x, b.x) + "px", top: Math.min(a.y, b.y) + "px",
    width: Math.abs(b.x - a.x) + "px", height: Math.abs(b.y - a.y) + "px",
  }
}
function onSelUp(ev) {
  window.removeEventListener("mousemove", onSelMove)
  window.removeEventListener("mouseup", onSelUp)
  const d = dragSel.value
  dragSel.value = null
  dragRect.value = null
  if (!d) return
  const end = llAt(ev)
  const s = Math.min(d.start.lat, end.lat), n = Math.max(d.start.lat, end.lat)
  const west = Math.min(d.start.lon, end.lon), e = Math.max(d.start.lon, end.lon)
  // (a click picks the tile under the pointer: a tiny box)
  const eps = 1e-7
  const s2 = n - s < eps ? s - eps : s, n2 = n - s < eps ? n + eps : n
  const w2 = e - west < eps ? west - eps : west, e2 = e - west < eps ? e + eps : e
  act(`uiPregenSelect(${s2}, ${w2}, ${n2}, ${e2})`)
}
function onPanMove(ev) {
  if (!pan) return
  const dx = ev.clientX - pan.x, dy = ev.clientY - pan.y
  pan.x = ev.clientX; pan.y = ev.clientY
  const nv = mm.pan(view.value.lat, view.value.lon, view.value.z, dx, dy)
  view.value = { lat: nv.lat, lon: nv.lon, z: view.value.z }
  scheduleQuery(350)
}
function onPanUp() {
  pan = null
  window.removeEventListener("mousemove", onPanMove)
  window.removeEventListener("mouseup", onPanUp)
}
function onWheel(ev) {
  const p = localXY(ev)
  const dz = ev.deltaY < 0 ? 1 : -1
  const z2 = Math.max(9, Math.min(Z, view.value.z + dz))
  if (z2 === view.value.z) return
  const nv = mm.zoomAt(view.value.lat, view.value.lon, view.value.z, z2, p.x, p.y, w.value, h.value)
  view.value = nv
  scheduleQuery(250)
}
function onDblClick(ev) {
  const p = localXY(ev)
  const z2 = Math.min(Z, view.value.z + 1)
  view.value = mm.zoomAt(view.value.lat, view.value.lon, view.value.z, z2, p.x, p.y, w.value, h.value)
  scheduleQuery(200)
}

// ---- drawing the geotile overlay --------------------------------------------------------------------
function drawGrid() {
  const cv = canvasEl.value
  if (!cv) return
  const ctx = cv.getContext("2d")
  if (!ctx) return
  ctx.clearRect(0, 0, cv.width, cv.height)
  const v = view.value, W = w.value, H = h.value
  const c = mm.project(v.lat, v.lon, v.z)
  const s = mm.TILE * Math.pow(2, v.z - Z)          // px a geotile
  const left0 = W / 2 - c.x, top0 = H / 2 - c.y
  // the grid lines of every geotile in view
  if (s >= 5) {
    const g = grid.value
    ctx.lineWidth = 1
    ctx.strokeStyle = "rgba(255,255,255,0.16)"
    const x0 = Math.max(0, Math.floor((0 - left0) / s)), x1 = Math.min((1 << Z) - 1, Math.ceil((W - left0) / s))
    const y0 = Math.max(0, Math.floor((0 - top0) / s)), y1 = Math.min((1 << Z) - 1, Math.ceil((H - top0) / s))
    for (let x = x0; x <= x1; x++) {
      const xa = Math.round(left0 + x * s) + 0.5
      ctx.beginPath(); ctx.moveTo(xa, 0); ctx.lineTo(xa, H); ctx.stroke()
    }
    for (let y = y0; y <= y1; y++) {
      const ya = Math.round(top0 + y * s) + 0.5
      ctx.beginPath(); ctx.moveTo(0, ya); ctx.lineTo(W, ya); ctx.stroke()
    }
  }
  const g = grid.value
  if (!g || !g.cells || g.cells.length < g.w * g.h) return
  for (let j = 0; j < g.h; j++) {
    const y = g.y0 + j
    const ya = Math.round(top0 + y * s), yb = Math.round(top0 + (y + 1) * s)
    if (yb < 0 || ya > H) continue
    for (let i = 0; i < g.w; i++) {
      const fl = g.cells[j * g.w + i]
      if (!fl) continue
      const x = g.x0 + i
      const xa = Math.round(left0 + x * s), xb = Math.round(left0 + (x + 1) * s)
      if (xb < 0 || xa > W) continue
      const rw = Math.max(1, xb - xa), rh = Math.max(1, yb - ya)
      if (fl & 1) { ctx.fillStyle = "rgba(46, 160, 67, 0.22)"; ctx.fillRect(xa, ya, rw, rh) }
      if (fl & 4) { ctx.fillStyle = "rgba(56, 132, 255, 0.26)"; ctx.fillRect(xa, ya, rw, rh) }
      if (fl & 8) { ctx.strokeStyle = "rgba(255, 230, 80, 0.75)"; ctx.lineWidth = 1; ctx.strokeRect(xa + 0.5, ya + 0.5, rw - 1, rh - 1) }
      if (fl & 2) {
        ctx.fillStyle = "rgba(255, 181, 74, 0.32)"; ctx.fillRect(xa, ya, rw, rh)
        ctx.strokeStyle = "rgba(255, 181, 74, 0.95)"; ctx.lineWidth = 2
        ctx.strokeRect(xa + 1, ya + 1, Math.max(1, rw - 2), Math.max(1, rh - 2))
      }
    }
  }
}

let frame = 0
watch([grid, view, w, h], () => {
  if (frame) return
  frame = requestAnimationFrame(() => { frame = 0; drawGrid() })
}, { deep: false })
watch(grid, () => { if (frame) return; frame = requestAnimationFrame(() => { frame = 0; drawGrid() }) })

// ---- lifecycle --------------------------------------------------------------------------------------
let resizeObs = null
function resize() {
  const el = mapEl.value
  if (!el) return
  const r = el.getBoundingClientRect()
  if (r.width > 0 && r.height > 0) {
    w.value = Math.round(r.width)
    h.value = Math.round(r.height)
    nextTick(drawGrid)
  }
}
onMounted(() => {
  mounted = true
  resize()
  if (window.ResizeObserver && mapEl.value) {
    resizeObs = new ResizeObserver(resize)
    resizeObs.observe(mapEl.value)
  }
  // start on the player when in the world
  engineLua("beamngEarth_settings and beamngEarth_settings.uiMapState and beamngEarth_settings.uiMapState() or nil", st => {
    const p = st && st.player
    if (p && Number.isFinite(p.lat) && Number.isFinite(p.lon)) {
      view.value = { lat: p.lat, lon: p.lon, z: 15 }
    }
    scheduleQuery(0)
  })
  scheduleQuery(150)
  askMapTiles()
  drawGrid()
})
onUnmounted(() => {
  mounted = false
  clearTimeout(qTimer); clearTimeout(qPoll); clearTimeout(tileTimer)
  if (frame) cancelAnimationFrame(frame)
  if (resizeObs) resizeObs.disconnect()
  window.removeEventListener("mousemove", onSelMove); window.removeEventListener("mouseup", onSelUp)
  window.removeEventListener("mousemove", onPanMove); window.removeEventListener("mouseup", onPanUp)
  typing(false)
})
</script>

<style scoped lang="scss">
.earth-pregen {
  display: flex;
  flex-direction: column;
  gap: 10px;
  color: #eee;
}
.pregen-head {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}
.pregen-title { font-size: 1.15em; font-weight: 600; }
.pregen-legend { display: flex; gap: 12px; font-size: 0.85em; opacity: 0.9; }
.pregen-legend .lg { display: inline-flex; align-items: center; gap: 5px; }
.pregen-legend i { display: inline-block; width: 12px; height: 12px; border-radius: 2px; border: 1px solid rgba(255,255,255,0.35); }
.pregen-legend .built i { background: rgba(46, 160, 67, 0.45); }
.pregen-legend .sel i { background: rgba(255, 181, 74, 0.5); border-color: #ffb54a; }
.pregen-legend .pack i { background: rgba(56, 132, 255, 0.5); border-color: #4f8cff; }
.pregen-head-actions { margin-left: auto; display: flex; gap: 6px; }
.pregen-body {
  display: flex;
  gap: 12px;
  align-items: stretch;
}
.pregen-map {
  position: relative;
  flex: 1 1 auto;
  min-width: 320px;
  height: 58vh;
  min-height: 320px;
  overflow: hidden;
  background: #1a1d21;
  border-radius: 6px;
  cursor: crosshair;
  user-select: none;
}
.pregen-map .map-tile {
  position: absolute;
  pointer-events: none;
  user-select: none;
}
.pregen-canvas {
  position: absolute;
  left: 0;
  top: 0;
  pointer-events: none;
}
.pregen-selrect {
  position: absolute;
  border: 2px solid #ffb54a;
  background: rgba(255, 181, 74, 0.15);
  pointer-events: none;
}
.pregen-hint {
  position: absolute;
  left: 8px;
  bottom: 8px;
  font-size: 0.78em;
  padding: 4px 8px;
  background: rgba(0, 0, 0, 0.55);
  border-radius: 4px;
  pointer-events: none;
}
.pregen-toast {
  position: absolute;
  left: 50%;
  top: 10px;
  transform: translateX(-50%);
  background: rgba(0, 0, 0, 0.7);
  padding: 4px 10px;
  border-radius: 4px;
  font-size: 0.85em;
}
.pregen-side {
  flex: 0 0 300px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  max-height: 58vh;
  min-height: 320px;
  padding-right: 2px;
}
.pregen-label { font-size: 0.85em; opacity: 0.75; margin-top: 2px; }
.pregen-input {
  width: 100%;
  box-sizing: border-box;
  padding: 6px 8px;
  border-radius: 4px;
  border: 1px solid rgba(255,255,255,0.25);
  background: rgba(0,0,0,0.35);
  color: #eee;
}
.pregen-line { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 0.9em; }
.pregen-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.pregen-note { font-size: 0.82em; opacity: 0.85; }
.pregen-note.is-warn { color: #ffcf70; }
.pregen-note.is-error { color: #ff8a80; }
.pregen-area { border: 1px solid rgba(255,255,255,0.15); border-radius: 4px; padding: 6px 8px; display: flex; flex-direction: column; gap: 4px; }
.pregen-progress { height: 5px; background: rgba(255,255,255,0.12); border-radius: 3px; overflow: hidden; }
.pregen-progress-fill { height: 100%; background: #ffb54a; transition: width 0.2s; }
.pregen-badge { font-size: 0.72em; padding: 1px 5px; border-radius: 3px; background: rgba(255, 181, 74, 0.25); color: #ffcf70; }
.pregen-packs { display: flex; flex-direction: column; gap: 6px; margin-top: 4px; }
.pregen-pack { display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 6px 8px; border: 1px solid rgba(255,255,255,0.14); border-radius: 4px; }
.pregen-pack.active { border-color: #4f8cff; background: rgba(56, 132, 255, 0.12); }
.pregen-pack-name { font-size: 0.9em; font-weight: 600; }
.pregen-pack-meta { font-size: 0.75em; opacity: 0.65; }
.pregen-pack-actions { display: flex; gap: 4px; flex-shrink: 0; }
</style>
