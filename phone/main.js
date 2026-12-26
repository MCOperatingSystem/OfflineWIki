// SPDX-License-Identifier: GPL-3.0-or-later
import { h, fill, icon, phone, keep, go, home, back, screen, sheet, confirm, toast, ib, button, card, head, row, slider, search, segment, progress, empty, size } from './kit/kit.js'

const MONTHS = 'January February March April May June July August September October November December'.split(' ')
const month = d => d ? `${MONTHS[+d.slice(5) - 1]} ${d.slice(0, 4)}` : ''
const left = s => !s || s > 30 * 86400 ? '' : s >= 3600 ? `about ${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min left` : `about ${Math.max(1, Math.floor(s / 60))} min left`
const nameOf = path => path.slice(2).replace(/_/g, ' ')
let book, places = ['phone'], text = keep.get('text', 100), night = keep.get('night', 'phone')
const dark = () => night === 'phone' ? document.documentElement.classList.contains('dark') : night === 'dark'
const looks = () => ({ dark: dark(), text })

// ---------------------------------------------------------------- getting Wikipedia

let onDownload = null
phone.on('download', d => onDownload && onDownload(d))
phone.on('over', d => {
  book = d.book
  book && !d.wrong ? read() : get()
  if (d.wrong) confirm('The download stopped', d.wrong, 'OK', { no: null })
})

function downloading(now, close) {
  const bar = progress(now.total ? now.done / now.total : null), big = h('div.percent'), note = h('div.dim')
  onDownload = d => {
    const part = d.total ? d.done / d.total : 0
    bar.set(d.total ? part : null)
    big.textContent = Math.floor(part * 100) + '%'
    note.textContent = d.note || [`${size(d.done)} of ${size(d.total)}`, d.speed && size(d.speed) + '/s', left(d.left)].filter(Boolean).join(' · ')
  }
  onDownload(now)
  return h('div.card.pad.gap', h('div.title', 'Downloading Wikipedia'), big, bar, note,
    h('div.dim', 'You can use other apps meanwhile. If the internet drops, it carries on by itself.'),
    button('Pause', async () => { await phone.call('pause'); close && close() }, { kind: 'tonal wide', icon: 'pause' }))
}

async function get(more) {
  const body = h('div.gap'), s = screen({ title: more ? 'Get another Wikipedia' : 'Offline Wikipedia', big: !more, left: () => onDownload = null },
    h('div.hello', more ? 'It replaces the one you have now, once it’s ready.' : 'Download Wikipedia once. After that every article opens right away, even with no internet.'), body)
  more ? go(s) : home(s)
  const now = (await phone.call('state')).download
  if (now) return fill(body, downloading(now, more && back))
  offer(body)
}

async function offer(body) {
  fill(body, h('div.card.pad.gap', h('div', 'Looking up the newest Wikipedia…'), progress(null)))
  const own = button('I already have a .zim file', async () => {
    const [f] = await phone.pick()
    if (!f) return
    book = (await phone.call('use', { path: f.path, name: f.name })).book
    read()
  }, { kind: 'plain wide', icon: 'folder_open' })
  let list
  try { list = await phone.call('books') } catch (e) {
    return fill(body, empty('wifi', e.message, 'You only need the internet for the download.', button('Try again', () => offer(body), { icon: 'refresh' })), own)
  }
  fill(body, card(list.map(b => {
    const fits = places.filter(p => b.places[p] && b.places[p].fits)
    const mine = book && book.file === b.id
    return h('button.row.book', { class: fits.length || mine ? '' : 'no', onclick: () => mine ? toast('You have this one already.') : take(b, fits, body) },
      h('div.mid', h('div.name', b.title), h('div.dim', b.about), !fits.length && !mine && h('div.warn', `Needs ${size(b.size + 1e9)} free. Your phone has ${size(b.places.phone.free)}.`)),
      h('div.size', mine ? icon('check') : [h('b', size(b.size)), b.part && h('span', 'half done')]))
  })), h('div.dim.note', `Without pictures, from Kiwix. Newest: ${month(list[0].date)}.`), own)
}

async function take(b, fits, body) {
  if (!fits.length) return confirm('Not enough room', `${b.title} needs ${size(b.size + 1e9)} free, and your phone has ${size(b.places.phone.free)}. Make room, or pick a smaller one.`, 'OK', { no: null })
  let place = fits[0]
  const start = async sure => {
    const r = await phone.call('download', { id: b.id, place, sure })
    if (r.ask) { if (await confirm('Use mobile data?', `You’re not on Wi-Fi. This downloads ${size(r.ask)}.`, 'Download anyway')) return start(true); return }
    s.close()
    fill(body, downloading((await phone.call('state')).download || { done: 0, total: b.size }, book && back))
  }
  const s = sheet(b.title, h('div.dim', b.about), h('div', `${size(b.size)}, from ${month(b.date)}`),
    fits.length > 1 && segment([['phone', `Phone (${size(b.places.phone.free)} free)`], ['card', `Memory card (${size(b.places.card.free)} free)`]], place, v => place = v),
    button(b.part ? 'Carry on downloading' : 'Download', () => start(false), { kind: 'wide', icon: 'download' }),
    b.part && button('Throw the half download away', async () => { await phone.call('forget'); s.close(); offer(body) }, { kind: 'plain wide' }))
}

// ---------------------------------------------------------------- reading

let trail = [], page = null, frame, shown = null, bar, star, note, askAt = 0
const url = path => '/~/w/' + path.split('/').map(encodeURIComponent).join('/')
const saved = () => keep.get('saved', [])
const title = () => { try { return frame.contentDocument.title || nameOf(page.path) } catch (e) { return nameOf(page.path) } }

function read() {
  trail = []; page = null; onDownload = null
  frame = h('iframe', { title: 'Article', sandbox: 'allow-same-origin', onload: loaded })
  bar = progress(null); bar.classList.add('loading')
  const find = h('button.find', { onclick: finding }, icon('search'), shown = h('span', 'Search Wikipedia'))
  star = h('button', { onclick: keepIt }, h('span', icon('bookmark')), 'Save')
  note = h('div')
  const foot = h('nav.tabs', h('button', { onclick: () => open(book.main) }, h('span', icon('home')), 'Front page'),
    h('button', { onclick: contents }, h('span', icon('list')), 'Contents'),
    h('button', { onclick: async () => open(await phone.call('random')) }, h('span', icon('casino')), 'Random'), star)
  const s = screen({ title: '', big: true, actions: ib('more_vert', 'More', more), tabs: foot, flush: true, beforeBack: stepBack }, bar, note, frame)
  s.classList.add('reader')
  s.heading.replaceWith(find)
  home(s)
  open(keep.get('last', null) || book.main)
  phone.call('update').then(u => u && fill(note, h('div.newer', h('div', `A newer Wikipedia is out (${month(u.date)}, ${size(u.size)}).`),
    button('See it', () => { fill(note); get(true) }, { kind: 'small tonal' }), ib('close', 'Not now', () => fill(note)))))
}

function open(path, { hash = '', at = 0, again } = {}) {
  if (!path) return
  if (page && !again) { page.at = scroller() ? scroller().scrollTop : 0; trail.push(page); if (trail.length > 200) trail.shift() }
  page = { path, hash, at }
  bar.style.display = ''
  frame.contentWindow.location.replace(url(path))
}
const scroller = () => frame.contentDocument && frame.contentDocument.scrollingElement
function stepBack() {
  if (!trail.length) return false
  const p = trail.pop()
  open(p.path, { at: p.at, again: true })
  return true
}
function loaded() {
  const doc = frame.contentDocument
  if (!page || !doc || !doc.location.href.startsWith('http')) return
  bar.style.display = 'none'
  // (a redirect's own name stays in the address, like on Wikipedia)
  keep.set('last', page.path)
  for (const t of doc.querySelectorAll('table')) if (!t.closest('.mcos-wide')) {
    const w = doc.createElement('div'); w.className = 'mcos-wide'; t.replaceWith(w); w.append(t)
    if (/infobox|sidebar/.test(t.className)) { t.style.float = 'none'; t.style.width = '100%'; t.style.margin = '0' }
  }
  doc.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a[href]')
    if (!a) return
    e.preventDefault()
    const to = new URL(a.getAttribute('href'), doc.baseURI)
    if (to.origin !== location.origin) return /^https?:$/.test(to.protocol) && leave(to.href)
    const path = decodeURIComponent(to.pathname.replace(/^\/~\/w\//, '')), hash = decodeURIComponent(to.hash.slice(1))
    if (path === page.path) return jump(hash)
    open(path, { hash })
  })
  shown.textContent = title()
  star.classList.toggle('on', saved().some(x => x.path === page.path))
  if (page.hash) jump(page.hash); else if (scroller()) scroller().scrollTop = page.at
}
function jump(id) {
  const el = frame.contentDocument.getElementById(id)
  if (!el) return
  for (let d = el; d; d = d.parentElement) if (d.tagName === 'DETAILS') d.open = true
  el.scrollIntoView()
}
async function leave(href) {
  if (await confirm('Open this website?', href.replace(/^https?:\/\/(www\.)?/, '').slice(0, 120) + '. It needs the internet.', 'Open')) phone.open(href)
}

function contents() {
  const heads = [...frame.contentDocument.querySelectorAll('h2,h3')].filter(x => x.textContent.trim())
  const s = sheet(title(), heads.length ? null : h('div.dim', 'This article has no sections.'))
  if (!heads.length) return
  s.in.classList.add('list')
  s.in.append(h('button.row', { onclick: () => { s.close(); scroller().scrollTop = 0 } }, 'Start'), ...heads.map(x => h('button.row', { class: x.tagName === 'H3' ? 'deep' : '', onclick() {
    s.close()
    for (let d = x; d; d = d.parentElement) if (d.tagName === 'DETAILS') d.open = true
    x.scrollIntoView()
  } }, x.textContent.replace(/\[edit\]/, '').trim())))
}

function keepIt() {
  const on = saved().some(x => x.path === page.path)
  keep.set('saved', on ? saved().filter(x => x.path !== page.path) : [{ path: page.path, title: title() }, ...saved()])
  star.classList.toggle('on', !on)
  toast(on ? 'Not saved any more' : 'Saved. Find it under Search.')
}

function finding() {
  const box = h('div')
  let turn = 0
  const pick = x => { back(); keep.set('recent', [x, ...keep.get('recent', []).filter(r => r.path !== x.path)].slice(0, 12)); open(x.path) }
  const lines = (list, i) => card(list.map(x => row({ name: x.title, end: icon(i || 'chevron_right'), onclick: () => pick(x) })))
  const before = () => {
    const s = saved(), r = keep.get('recent', [])
    if (!s.length && !r.length) return fill(box, empty('menu_book', 'What do you want to know?', 'Type the start of an article’s name.'))
    fill(box, s.length > 0 && [head('Saved'), lines(s, 'bookmark')], r.length > 0 && [head('Looked up before'), lines(r, 'history')])
  }
  const f = search('Search Wikipedia', async q => {
    const me = ++turn
    if (!q.trim()) return before()
    const got = await phone.call('search', { text: q })
    if (me !== turn) return
    fill(box, got.length ? lines(got) : empty('search', 'No article starts with that', 'Check the spelling, or type fewer letters.'))
  })
  const s = screen({ title: '' }, box)
  s.heading.replaceWith(h('div', { style: { flex: 1, paddingRight: '8px' } }, f))
  go(s); before()
  f.querySelector('input').focus()
}

function more() {
  const redraw = async () => { keep.set('text', text); keep.set('night', night); await phone.call('look', looks()); page.at = scroller().scrollTop; open(page.path, { at: page.at, again: true }) }
  const big = h('b', text + '%')
  const s = sheet('', h('div.between', h('span', 'Text size'), big),
    h('div', slider(text, v => { text = v; big.textContent = v + '%'; frame.contentDocument.body.style.setProperty('font-size', v + '%', 'important') }, { min: 70, max: 200, step: 10 })),
    segment([['phone', 'Like the phone'], ['light', 'Light'], ['dark', 'Dark']], night, v => { night = v; redraw() }),
    card(row({ icon: 'download', name: 'Get another Wikipedia', about: `You have: ${book.title}${book.date ? `, from ${month(book.date)}` : ''} (${size(book.size)})`, onclick: () => { s.close(); get(true) } }),
      row({ icon: 'delete', name: 'Delete it from this phone', end: null, onclick: async () => {
        s.close()
        if (!await confirm('Delete Wikipedia?', `This frees ${size(book.size)}. You can download it again.`, 'Delete', { danger: true })) return
        await phone.call('remove'); book = null; keep.set('last', null); get()
      } })),
    h('div.dim', 'Text from Wikipedia, CC BY-SA 4.0. Packed by Kiwix.'))
  s.done.then(() => { keep.set('text', text); phone.call('look', looks()) })
}
phone.on('dark', () => page && night === 'phone' && phone.call('look', looks()).then(() => open(page.path, { at: scroller() ? scroller().scrollTop : 0, again: true })))

export const started = phone.call('start', looks()).then(s => { book = s.book; places = s.places; book ? read() : get() })
