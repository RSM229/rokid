<template>
  <el-dialog
    :model-value="visible"
    title="地图选点"
    width="820px"
    top="6vh"
    @update:model-value="(v: boolean) => emit('update:visible', v)"
  >
    <div class="map-toolbar">
      <el-input
        v-model="keyword"
        placeholder="搜索地址 / 地点名称，如：广州塔"
        clearable
        @keyup.enter="search"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-button type="primary" :loading="searching" @click="search">搜索</el-button>
      <span class="map-tip">可在地图上直接点击选点</span>
    </div>

    <div v-if="results.length" class="map-results">
      <div
        v-for="(r, i) in results"
        :key="i"
        class="map-result"
        @click="pickResult(r)"
      >
        <span class="result-name">{{ resultLabel(r) }}</span>
        <span class="result-coord">{{ r.geometry?.coordinates?.[0]?.toFixed(5) }}, {{ r.geometry?.coordinates?.[1]?.toFixed(5) }}</span>
      </div>
    </div>
    <div v-else-if="searched && !searching" class="map-empty">未找到匹配地址，可直接在地图上点选</div>

    <div ref="mapEl" class="map-canvas"></div>

    <div class="map-form">
      <div class="map-field">
        <span class="map-label">项目地点</span>
        <el-input v-model="addressText" placeholder="点击地图后会自动回填，也可自行修改" maxlength="256" />
      </div>
      <div class="map-coords">
        经度 {{ picked.longitude || '-' }} ｜ 纬度 {{ picked.latitude || '-' }}
        <span class="map-coord-hint">（WGS84，用于天气与定位）</span>
      </div>
    </div>

    <template #footer>
      <el-button @click="emit('update:visible', false)">取消</el-button>
      <el-button type="primary" :disabled="!picked.latitude || !picked.longitude" @click="confirm">
        使用此地址
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'

const props = defineProps<{
  visible: boolean
  address?: string
  latitude?: string
  longitude?: string
}>()
const emit = defineEmits<{
  'update:visible': [value: boolean]
  confirm: [value: { address: string; latitude: string; longitude: string }]
}>()

// ---- WGS84 ↔ GCJ-02（高德瓦片是 GCJ-02；库里存 WGS84 供天气/定位使用）----
const PI = Math.PI
const A = 6378245.0
const EE = 0.00669342162296594323

function outOfChina(lng: number, lat: number) {
  return !(lng > 73.66 && lng < 135.05 && lat > 3.86 && lat < 53.55)
}
function transformLat(x: number, y: number) {
  let ret = -100 + 2 * x + 3 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x))
  ret += (20 * Math.sin(6 * x * PI) + 20 * Math.sin(2 * x * PI)) * 2 / 3
  ret += (20 * Math.sin(y * PI) + 40 * Math.sin(y / 3 * PI)) * 2 / 3
  ret += (160 * Math.sin(y / 12 * PI) + 320 * Math.sin(y * PI / 30)) * 2 / 3
  return ret
}
function transformLng(x: number, y: number) {
  let ret = 300 + x + 2 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x))
  ret += (20 * Math.sin(6 * x * PI) + 20 * Math.sin(2 * x * PI)) * 2 / 3
  ret += (20 * Math.sin(x * PI) + 40 * Math.sin(x / 3 * PI)) * 2 / 3
  ret += (150 * Math.sin(x / 12 * PI) + 300 * Math.sin(x / 30 * PI)) * 2 / 3
  return ret
}
function wgsToGcj(lng: number, lat: number): [number, number] {
  if (outOfChina(lng, lat)) return [lng, lat]
  let dLat = transformLat(lng - 105, lat - 35)
  let dLng = transformLng(lng - 105, lat - 35)
  const radLat = lat / 180 * PI
  let magic = Math.sin(radLat)
  magic = 1 - EE * magic * magic
  const sqrtMagic = Math.sqrt(magic)
  dLat = (dLat * 180) / ((A * (1 - EE)) / (magic * sqrtMagic) * PI)
  dLng = (dLng * 180) / (A / sqrtMagic * Math.cos(radLat) * PI)
  return [lng + dLng, lat + dLat]
}
function gcjToWgs(lng: number, lat: number): [number, number] {
  if (outOfChina(lng, lat)) return [lng, lat]
  const [gLng, gLat] = wgsToGcj(lng, lat)
  return [lng * 2 - gLng, lat * 2 - gLat]
}

// ---- 地图实例 ----
const mapEl = ref<HTMLElement | null>(null)
let map: L.Map | null = null
let marker: L.Marker | null = null
const pinIcon = L.divIcon({
  className: 'map-pin',
  html: '<div class="map-pin-dot"></div>',
  iconSize: [20, 20],
  iconAnchor: [10, 10],
})

const keyword = ref('')
const searching = ref(false)
const searched = ref(false)
const results = ref<any[]>([])
const addressText = ref('')
const picked = ref({ address: '', latitude: '', longitude: '' })

function validCoord(v?: string) {
  const n = Number(v)
  return v !== undefined && v !== null && String(v).trim() !== '' && Number.isFinite(n)
}

function showMarker(gcjLng: number, gcjLat: number) {
  if (!map) return
  const pos = L.latLng(gcjLat, gcjLng)
  if (marker) {
    marker.setLatLng(pos)
  } else {
    marker = L.marker(pos, { icon: pinIcon, draggable: true }).addTo(map)
    marker.on('dragend', () => {
      const p = marker!.getLatLng()
      const [wgsLng, wgsLat] = gcjToWgs(p.lng, p.lat)
      setPicked(wgsLng, wgsLat)
      void reverseGeocode(wgsLng, wgsLat)
    })
  }
  map.setView(pos, Math.max(map.getZoom(), 14))
}

/** 把 WGS84 坐标落到高德瓦片上（需转 GCJ-02）。 */
function showWgsMarker(lng: number, lat: number) {
  const [gcjLng, gcjLat] = wgsToGcj(lng, lat)
  showMarker(gcjLng, gcjLat)
}

function setPicked(wgsLng: number, wgsLat: number, address?: string) {
  picked.value = {
    address: address ?? addressText.value,
    latitude: wgsLat.toFixed(6),
    longitude: wgsLng.toFixed(6),
  }
  addressText.value = picked.value.address
}

async function reverseGeocode(lng: number, lat: number) {
  try {
    const res = await fetch(
      `https://api.bigdatacloud.net/data/reverse-geocode-client?latitude=${lat}&longitude=${lng}&localityLanguage=zh`,
    )
    if (!res.ok) return
    const data = await res.json()
    const admin = (data.localityInfo?.administrative || []) as any[]
    // 省 / 市 / 区 / 街道，越靠后越细；丢掉“中国”这一级
    const parts = admin.slice(-4).map((x) => String(x?.name || '')).filter(Boolean)
    const text = parts.join('') || data.city || data.locality || ''
    if (text) {
      picked.value.address = text.slice(0, 256)
      addressText.value = picked.value.address
    }
  } catch {
    // 逆地理编码失败不阻断选点：用户可手动填写地点
  }
}

function onMapClick(e: L.LeafletMouseEvent) {
  const [wgsLng, wgsLat] = gcjToWgs(e.latlng.lng, e.latlng.lat)
  setPicked(wgsLng, wgsLat)
  void reverseGeocode(wgsLng, wgsLat)
}

function initMap() {
  if (map || !mapEl.value) return
  map = L.map(mapEl.value, { zoomControl: true, attributionControl: true })
  // 高德公开瓦片：国内可访问、免 Key。坐标为 GCJ-02，显示时已做转换。
  L.tileLayer(
    'https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=7&x={x}&y={y}&z={z}',
    { subdomains: ['1', '2', '3', '4'], maxZoom: 18, attribution: '© 高德地图' },
  ).addTo(map)
  map.on('click', onMapClick)
}

async function search() {
  const kw = keyword.value.trim()
  if (!kw) return
  searching.value = true
  searched.value = true
  results.value = []
  try {
    const res = await fetch(`https://photon.komoot.io/api/?q=${encodeURIComponent(kw)}&limit=8`)
    if (!res.ok) throw new Error(String(res.status))
    const data = await res.json()
    results.value = Array.isArray(data.features) ? data.features : []
    if (!results.value.length) ElMessage.info('未找到匹配地址，可直接在地图上点选')
  } catch {
    ElMessage.warning('地址搜索暂不可用，可直接在地图上点选')
  } finally {
    searching.value = false
  }
}

function resultLabel(r: any) {
  const p = r.properties || {}
  return [p.name, p.city || p.state, p.country].filter(Boolean).join(' · ')
}

function pickResult(r: any) {
  const [lng, lat] = r.geometry?.coordinates || []
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return
  const p = r.properties || {}
  const address = [p.name, p.city || p.state].filter(Boolean).join('') || String(p.name || '')
  showWgsMarker(lng, lat)
  setPicked(lng, lat, address)
  results.value = []
}

function confirm() {
  emit('confirm', {
    address: addressText.value.trim(),
    latitude: picked.value.latitude,
    longitude: picked.value.longitude,
  })
  emit('update:visible', false)
}

watch(
  () => props.visible,
  async (visible) => {
    if (!visible) return
    await nextTick()
    initMap()
    setTimeout(() => map?.invalidateSize(), 80)
    addressText.value = props.address || ''
    keyword.value = ''
    results.value = []
    searched.value = false
    if (validCoord(props.longitude) && validCoord(props.latitude)) {
      const lng = Number(props.longitude)
      const lat = Number(props.latitude)
      showWgsMarker(lng, lat)
      setPicked(lng, lat, props.address || '')
    } else if (map) {
      marker?.remove()
      marker = null
      map.setView([23.13, 113.28], 11)
      picked.value = { address: '', latitude: '', longitude: '' }
    }
  },
  { immediate: true },
)
</script>

<style scoped>
.map-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.map-tip {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  white-space: nowrap;
}
.map-results {
  max-height: 132px;
  overflow-y: auto;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  margin-bottom: 8px;
}
.map-result {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 10px;
  cursor: pointer;
  font-size: 13px;
}
.map-result:hover {
  background: var(--el-fill-color-light);
}
.result-coord {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.map-empty {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-bottom: 8px;
}
.map-canvas {
  height: 380px;
  width: 100%;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  z-index: 0;
}
.map-form {
  margin-top: 12px;
}
.map-field {
  display: flex;
  align-items: center;
  gap: 10px;
}
.map-label {
  width: 70px;
  flex: none;
  font-size: 13px;
  color: var(--el-text-color-regular);
}
.map-coords {
  margin: 6px 0 0 80px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.map-coord-hint {
  color: var(--el-text-color-placeholder);
}
</style>

<style>
/* 自定义图钉：避开 Leaflet 默认图标在打包后找不到图片的问题 */
.map-pin {
  background: transparent;
  border: none;
}
.map-pin-dot {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #409eff;
  border: 3px solid #fff;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.4);
}
.leaflet-container {
  font: inherit;
}
</style>
