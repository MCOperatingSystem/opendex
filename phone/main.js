// SPDX-License-Identifier: GPL-3.0-or-later
import { h, fill, icon, phone, keep, go, home, back, screen, tabs, sheet, confirm, toast, ib, button, card, head, row, search, chip, progress, empty, size } from './kit/kit.js'

const FILES = ['MANAGE_EXTERNAL_STORAGE', 'READ_EXTERNAL_STORAGE', 'WRITE_EXTERNAL_STORAGE']
const KINDS = [['', 'All'], ['material', 'Materials'], ['model', 'Models'], ['hdri', 'Skies']]
const ICON = { material: 'texture', model: 'deployed_code', hdri: 'landscape', project: 'folder', image: 'image', zip: 'archive' }
// (the 3D view needs a WebView from 2021 or later; Play keeps it up to date on real phones)
const has3d = 'supports' in HTMLScriptElement && HTMLScriptElement.supports('importmap') && !!document.createElement('canvas').getContext('webgl2')
const bar = now => tabs([['My library', 'grid_view', mine], ['Free online', 'public', free]], now)
let s = { count: 0, kinds: [], folders: [] }, queue = []
const typeOf = id => id.split(':')[0]

/** A grid that fills while scrolling. */
function grid(page, tile) {
  const el = h('div.grid')
  let now = [], shown = 0
  const more = () => { for (const end = Math.min(now.length, shown + 60); shown < end; shown++) el.append(tile(now[shown])) }
  page.body.addEventListener('scroll', () => { const b = page.body; if (b.scrollTop + b.clientHeight > b.scrollHeight - 900) more() })
  return Object.assign(el, { put(list, none) { now = list; shown = 0; fill(el); more(); if (!list.length) fill(el, none) } })
}
const tileOf = (name, about, pic, onclick) => h('button.tile', { onclick }, pic, h('span.name', name), h('span.about', about))

// ---------------------------------------------------------------- small previews, drawn one at a time

let view = null, waiting = [], drawing = null, rest
addEventListener('message', e => {
  if (e.origin !== location.origin || !view || e.source !== view.contentWindow) return
  if (e.data.what === 'ready') { view.ok = true; next() }
  if (e.data.what === 'lost') { close(); }
  if (e.data.what === 'thumb' && drawing && e.data.id === drawing.id) done(e.data.ok ? view.contentWindow.result : '')
})
function close() { view && view.remove(); view = null; if (drawing) { drawing.none(); drawing = null } }
async function done(data) {
  const d = drawing; drawing = null
  clearTimeout(rest)
  await phone.call('drawn', { id: d.id, data }).catch(() => {})
  data ? d.show(data) : d.none()
  next()
}
async function next() {
  if (drawing) return
  waiting = waiting.filter(w => w.el.isConnected)
  const w = waiting.pop()
  if (!w) { clearTimeout(rest); rest = setTimeout(() => !drawing && close(), 8000); return }
  drawing = w
  let spec
  try { spec = await phone.call('draw', { id: w.id }) } catch (e) { spec = null }
  if (!spec) { w.none(); drawing = null; return next() }
  if (!view) {
    drawing = null; waiting.push(w)
    view = h('iframe.drawer', { src: '/~/web/render.html' })
    document.body.append(view)
    return
  }
  if (!view.ok) { drawing = null; waiting.push(w); return }
  clearTimeout(rest); rest = setTimeout(() => done(''), 40000)
  view.contentWindow.thumb(w.id, spec, 320)
}
function thumb(id) {
  const box = h('span.pic', icon(ICON[typeOf(id)] || 'image'))
  const show = src => fill(box, h('img', { src, alt: '' }))
  const img = h('img', { src: '/~/thumb?id=' + encodeURIComponent(id), alt: '', loading: 'lazy', onload: () => fill(box, img), onerror: () => {
    if (!has3d || !/^(material|model|hdri):/.test(id)) return
    waiting.unshift({ id, el: box, show, none() {} }); next()
  } })
  img.style.cssText = 'position:absolute;opacity:0'
  box.append(img)
  setTimeout(() => { img.style.cssText = '' }, 0)
  return box
}

// ---------------------------------------------------------------- my library

let text = '', kind = '', off = []
const on = (name, f) => off.push(phone.on(name, f))
const leaveTab = () => { off.forEach(f => f()); off = [] }

function mine() {
  leaveTab()
  const chips = h('div.chips.line'), note = h('div.dim.side'), top = h('div.gap')
  const page = screen({ title: 'My library', big: true, tabs: bar('My library'), returned: () => draw(), actions: ib('folder_open', 'Folders', folders) },
    search('Search', v => { text = v; clearTimeout(wait); wait = setTimeout(draw, 200) }, text), top, chips, note)
  const g = grid(page, ([id, name, about]) => tileOf(name, about, thumb(id), () => open(id)))
  let wait, last = ''
  page.body.append(g)
  const draw = async () => {
    if (kind && !s.kinds.some(k => k[0] === kind)) kind = ''
    fill(chips, s.kinds.length > 1 && [['', 'All', s.count], ...s.kinds].map(([k, label]) => chip(label + (k && !/s$/.test(label) ? 's' : ''), k === kind, () => { kind = k; draw() })))
    fill(top, !s.files && h('div.card.pad.gap', h('div.title', 'Show what’s on this phone?'), h('div.dim', 'OpenDex needs to see the phone’s files to find textures and models in them. It never moves or changes any.'),
      button('Allow', async () => { if (await phone.allow(FILES)) { s = await phone.call('start', { files: true }); draw() } }, { kind: 'wide' })))
    const list = await phone.call('find', { text, kind })
    note.textContent = s.scanning ? 'Looking through your folders…' : list.length ? `${list.length.toLocaleString('en')} asset${list.length === 1 ? '' : 's'}` : ''
    const now = JSON.stringify(list.map(x => x[0]))
    if (now === last && list.length) return
    last = now
    g.put(list, s.scanning ? null : text || kind ? empty('search', 'Nothing found', 'Try another word.') : empty('grid_view', 'Nothing here yet', 'Get free textures, models and skies online, or add a folder with yours.', button('Free online', free, { icon: 'public' })))
  }
  on('library', x => { s = x; draw() })
  home(page); draw()
}

async function folders() {
  if (!s.files) { if (!await phone.allow(FILES)) return; s = await phone.call('start', { files: true }) }
  const m = sheet('Folders OpenDex looks in', h('div.dim', 'Everything inside them is found, folders in folders too.'),
    card(s.folders.map(f => row({ icon: 'folder', name: f.split('/').pop(), about: f.replace('/storage/emulated/0/', ''), end: ib('close', 'Take out ' + f, async () => { m.close(); s = await phone.call('drop_folder', { path: f }); mine() }) }))),
    button('Add a folder', () => { m.close(); browse('') }, { kind: 'tonal wide', icon: 'add' }),
    button('Look again', () => { m.close(); phone.call('look', { full: true }) }, { kind: 'plain wide', icon: 'refresh' }))
}
async function browse(path) {
  const f = await phone.call('folders', { path })
  const name = f.up === null ? 'Phone storage' : f.path.split('/').pop()
  const page = go(screen({ title: name, foot: button('Use this folder', async () => {
    s = await phone.call('add_folder', { path: f.path }); mine()
  }, { kind: 'wide', icon: 'check' }) }, card(f.cards.map(c => row({ icon: 'storage', name: 'Memory card', onclick: () => browse(c) })), f.folders.map(n => row({ icon: 'folder', name: n, onclick: () => browse(f.path + '/' + n) }))),
  !f.folders.length && h('div.dim.side', 'No folders in here.')))
  return page
}

async function open(id) {
  const d = await phone.call('detail', { id })
  const box = h('div.view'), pic = () => fill(box, h('img', { src: '/~/thumb?id=' + encodeURIComponent(id), alt: '', onerror: e => e.target.replaceWith(icon(ICON[d.type] || 'image')) }))
  const show = async () => {
    if (!has3d && d.type !== 'image') { pic(); if (/material|model|hdri/.test(d.type)) box.append(h('div.old', 'To see it in 3D, update “Android System WebView” in Play.')); return }
    let spec
    try { spec = await phone.call('spec', { id }) } catch (e) { pic(); return toast(e.message) }
    if (!spec) return pic()
    if (spec.type === 'image') return fill(box, h('img', { src: spec.url, alt: '' }))
    const f = h('iframe', { src: '/~/web/render.html', title: '3D view' })
    addEventListener('message', function ready(e) { if (e.source !== f.contentWindow) return; if (e.data.what === 'ready') f.contentWindow.show(spec); if (e.data.what === 'shown') { box.dataset.shown = '1'; removeEventListener('message', ready) } })
    fill(box, f)
  }
  go(screen({ title: d.name }, box, h('div', h('div.dim', `${d.about} · ${size(d.size)}`), h('div.dim', 'In ' + d.folder)),
    h('div.buttons', button('Share', async () => {
      if (d.path) return phone.share({ path: d.path, mime: 'application/octet-stream' })
      toast('Packing it…'); phone.share({ path: await phone.call('packed', { id }), mime: 'application/zip' })
    }, { kind: 'tonal', icon: 'share' }), d.type === 'zip' && button('Unpack', async () => { await phone.call('unpack', { id }); toast('Unpacked'); back() }, { icon: 'folder_open' }),
    d.own && button('Delete', async () => { if (await confirm(`Delete ${d.name}?`, 'You can download it again.', 'Delete', { danger: true })) { await phone.call('remove', { id }); back() } }, { kind: 'danger', icon: 'delete' })),
    card(d.files.map(([n, label]) => row({ name: label, about: n })))))
  show()
}

// ---------------------------------------------------------------- free online

let words = '', sort = ''
function free() {
  leaveTab()
  const chips = h('div.chips.line'), line = h('div')
  let wait, turn = 0
  const page = screen({ title: 'Free online', big: true, tabs: bar('Free online') },
    search('Search Poly Haven and ambientCG', v => { words = v; clearTimeout(wait); wait = setTimeout(draw, 250) }, words), chips, line)
  const tiles = {}
  const g = grid(page, ([id, name, about, pic, have]) => {
    const p = h('span.pic', h('img', { src: pic, alt: '', loading: 'lazy' }), have && h('span.have', icon('check')))
    return tiles[id] = tileOf(name, about, p, () => offer(id, name, about, pic))
  })
  page.body.append(g)
  const draw = async () => {
    const me = ++turn
    fill(chips, KINDS.map(([k, label]) => chip(label, k === sort, () => { sort = k; draw() })))
    if (!g.children.length) fill(g, h('div.wide', h('div.dim', 'Getting the list…'), progress(null)))
    try {
      const list = await phone.call('online_find', { text: words, kind: sort })
      if (me === turn) g.put(list, empty('search', 'Nothing found', 'Try another word.'))
    } catch (e) { if (me === turn) fill(g, empty('wifi', e.message, '', button('Try again', draw, { icon: 'refresh' }))) }
  }
  const downloads = q => {
    queue = q
    fill(line, q.length > 0 && h('div.card.pad.down', h('div.mid', h('div', `Downloading ${q[0].name}` + (q.length > 1 ? `, then ${q.length - 1} more` : '')), h('div', { style: { paddingTop: '8px' } }, bar2(q[0].part))), ib('close', 'Stop', () => phone.call('online_stop'))))
  }
  const bar2 = part => progress(part || null)
  on('downloads', downloads); downloads(queue)
  on('downloaded', d => { const t = tiles[d.id]; if (t && !d.wrong) t.firstChild.append(h('span.have', icon('check'))) })
  home(page); draw()
}
async function offer(id, name, about, pic) {
  const box = h('div.gap', progress(null))
  const m = sheet(name, h('div.offer', h('img', { src: pic, alt: '' }), h('div', h('div.dim', about), h('div.dim', 'Free for anything (CC0)'))), box)
  let o
  try { o = await phone.call('online_choices', { id }) } catch (e) { return fill(box, h('div', e.message)) }
  const get = i => { m.close(); phone.call('online_get', { id, choice: i }) }
  fill(box, h('div.dim', 'Pick a size'), h('div.sizes', o.choices.map(([label, n], i) => h('button.sizeb', { class: i === o.best ? 'on' : '', onclick: () => get(i) }, h('b', label.replace(/-JPG$/, '')), n > 0 && h('span', size(n))))),
    button('See its web page', () => phone.open(o.page), { kind: 'plain wide', icon: 'open_in_new' }))
}
phone.on('downloads', q => queue = q)
phone.on('library', x => s = x)
phone.on('downloaded', d => d.wrong ? d.wrong !== 'stopped' && confirm(`${d.name} wasn’t downloaded`, d.wrong, 'OK', { no: null }) : toast(`${d.name} is in your library`))

export const started = phone.allowed(FILES).then(files => phone.call('start', { files: !!files })).then(() => phone.call('state')).then(x => { s = x; s.count || s.files ? mine() : free() })
