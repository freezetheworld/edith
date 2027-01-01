"""The scripts the engine runs inside the page: the numbered listing the model reads, and finding a control by its name.

Why this is more than a CSS selector over buttons and links: modern apps (Facebook, Google, every React design system)
build menus, dropdowns, switches and options out of plain divs carrying an ARIA role, and render them in a layer added at
the end of the page. The old listing knew only button/link/tab roles and stopped at the first 80 elements in page order,
so an open "⋯" menu on a busy feed was simply not in it: its items were visible as text but had no number to click.

So the listing
- takes every role a person can click or type into (menuitem, option, checkbox, switch, combobox…), plus native controls;
- finds the open layers (dialogs, menus, list boxes, popovers) and lists their controls first, topmost layer first, so the
  cap can never cut off what is in front of the page;
- leaves out controls a layer covers (they cannot be clicked anyway) and nested duplicates (a role=button inside a link
  with the same name);
- reports ARIA state (checked, expanded, selected, opens a menu) and which element has the keyboard focus.

Both scripts share one prelude, so "the control named X" means the same thing to the listing and to a click by name.

What the page text is (docs/36): the text on screen now, half a screen above and below, without the site's header, nav and
footer. It used to be the first 5,000 characters of the whole body, so on a feed it never changed as she scrolled, and on
LinkedIn a third of it was skip links, the nav bar and a 40-language picker, re-sent on every step.

Where the page scrolls: many apps (LinkedIn among them) never scroll the window; an inner container does. The scroller is
the scrollable element under the middle of the screen (inside an open dialog first), else the window. Reporting the window's
position there said "0/937" forever and she concluded the page was hung.

Zero-width spaces (U+200B, U+2060, U+FEFF) are dropped from everything we read: LinkedIn puts them between words, they hide
nothing from her once removed, and they set off the injection scanner's hidden-characters rule on every LinkedIn step.
"""

PRELUDE = r"""
  const ROLES = ['button','link','tab','menuitem','menuitemcheckbox','menuitemradio','option','checkbox','radio',
                 'switch','combobox','treeitem','slider','spinbutton','searchbox','textbox'];
  const SEL = ['a[href]','button','input:not([type=hidden])','textarea','select','summary',
               '[contenteditable=true]','[contenteditable=""]','[aria-haspopup]:not([aria-haspopup=false])']
              .concat(ROLES.map(r => `[role=${r}]`)).join(',');
  const LAYER_SEL = 'dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true],[role=menu],[role=listbox]';
  const ZW = /[​⁠﻿]/g;
  const clean = s => String(s || '').replace(ZW, '').replace(/\s+/g, ' ').trim();

  // Every match, including inside open shadow roots (web components hide their buttons there).
  const deepAll = (sel) => {
    const out = [];
    const walk = (root) => {
      root.querySelectorAll(sel).forEach(e => out.push(e));
      root.querySelectorAll('*').forEach(e => { if (e.shadowRoot) walk(e.shadowRoot); });
    };
    walk(document);
    return out;
  };

  // Out of reach by design: inside an `inert` subtree, or hidden from assistive tech. LinkedIn draws its sticky profile
  // header (with a second "Invite X to connect") inert and aria-hidden at the top of the page; listed first, it took both
  // of EDITH's Connect clicks in chat 61 and timed out each time, while the real button sat below it (docs/36).
  const unreachable = (el) => !!(el.closest('[inert], [aria-hidden="true"]'));

  const onScreen = (el) => {
    if (unreachable(el)) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) return false;
    const st = getComputedStyle(el);
    return st.visibility !== 'hidden' && st.display !== 'none';
  };

  const byIds = (ids) => ids.split(/\s+/).map(id => document.getElementById(id)).filter(Boolean)
                            .map(e => e.innerText || e.textContent).join(' ');
  const isField = (el) => ['input','textarea','select'].includes(el.tagName.toLowerCase());
  // A field's name is its label, never its value (the value is state). Icon buttons are named by their image or svg.
  const nameOf = (el) => {
    const aria = el.getAttribute('aria-label');
    if (clean(aria)) return clean(aria);
    const by = el.getAttribute('aria-labelledby');
    if (by && clean(byIds(by))) return clean(byIds(by));
    if (isField(el)) return clean((el.labels && el.labels[0] ? el.labels[0].innerText : '') || el.placeholder || el.name || el.title);
    if (clean(el.innerText)) return clean(el.innerText);
    const pic = el.querySelector('img[alt]:not([alt=""]),[aria-label]');
    if (pic) return clean(pic.getAttribute('alt') || pic.getAttribute('aria-label'));
    const t = el.querySelector('svg title');
    if (t) return clean(t.textContent);
    return clean(el.value || el.title);
  };

  const roleOf = (el) => {
    const r = el.getAttribute('role');
    if (r) return r;
    const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea' || el.isContentEditable) return 'textbox';
    if (tag === 'input') return ({checkbox: 'checkbox', radio: 'radio', submit: 'button', button: 'button', reset: 'button',
                                  search: 'searchbox', range: 'slider', number: 'spinbutton', file: 'button'})[type] || 'textbox';
    return tag === 'summary' ? 'button' : (tag === 'button' ? 'button' : tag);
  };

  // Something floating over the page: positioned fixed/absolute itself or within a few ancestors.
  const floating = (el) => {
    for (let e = el, i = 0; e && e !== document.body && i < 8; e = e.parentElement, i++) {
      const p = getComputedStyle(e).position;
      if (p === 'fixed' || p === 'absolute') return true;
    }
    return false;
  };

  // Open layers, topmost first. A dialog always counts; a menu or list box only while it floats (a sidebar built as
  // role=menu is page, not popup). Reverse page order puts a layer inside another, and a later portal, first.
  const layers = deepAll(LAYER_SEL).filter(onScreen).filter(el => {
    const r = el.getAttribute('role');
    return el.tagName === 'DIALOG' || r === 'dialog' || r === 'alertdialog' || el.getAttribute('aria-modal') === 'true' || floating(el);
  }).reverse();
  const layerOf = (el) => { for (let i = 0; i < layers.length; i++) if (layers[i].contains(el)) return i; return -1; };

  // Hidden behind an open layer: the point a click would land on belongs to a layer the element is not in.
  const coveredByLayer = (el) => {
    if (!layers.length) return false;
    const r = el.getBoundingClientRect();
    const x = Math.min(Math.max(r.left + r.width / 2, 0), innerWidth - 1), y = Math.min(Math.max(r.top + r.height / 2, 0), innerHeight - 1);
    const root = el.getRootNode();
    const hit = (root.elementFromPoint ? root : document).elementFromPoint(x, y);
    if (!hit || el.contains(hit) || hit.contains(el)) return false;
    const over = layerOf(hit);
    return over !== -1 && over !== layerOf(el);
  };

  // Laid out and not hidden, wherever it is on the page (off screen counts).
  const shown = (el) => {
    if (unreachable(el)) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) return false;
    const st = getComputedStyle(el);
    return st.visibility !== 'hidden' && st.display !== 'none';
  };

  // The element that scrolls what is under the middle of the screen (inside the topmost layer first), else the window.
  const scroller = () => {
    const de = document.scrollingElement || document.documentElement;
    const can = (el) => {
      if (el.scrollHeight - el.clientHeight < 40) return false;
      const o = getComputedStyle(el).overflowY;
      return o === 'auto' || o === 'scroll' || o === 'overlay';
    };
    const from = (x, y) => {
      for (let e = document.elementFromPoint(x, y); e && e !== document.body && e !== de; e = e.parentElement) if (can(e)) return e;
      return null;
    };
    let el = null;
    if (layers.length) {
      const r = layers[0].getBoundingClientRect();
      el = from(r.left + r.width / 2, r.top + r.height / 2);
    }
    if (!el) el = from(innerWidth / 2, innerHeight / 2);
    if (!el && de.scrollHeight - innerHeight < 40) {
      let area = 0;  // the window does not scroll and the middle is not in a scroller: take the biggest one on screen
      for (const e of document.querySelectorAll('body *')) {
        if (e.scrollHeight - e.clientHeight < 40 || !can(e)) continue;
        const r = e.getBoundingClientRect(), a = Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0)) * Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
        if (a > area) { area = a; el = e; }
      }
    }
    // Aim the wheel at a point of the scroller that nothing pinned (a cookie bar, a chat bubble) sits on: the wheel goes to
    // whatever is under the pointer, and a fixed bar does not scroll.
    const aim = (target, box) => {
      const top = Math.max(box.top, 0), bottom = Math.min(box.bottom, innerHeight), left = Math.max(box.left, 0), right = Math.min(box.right, innerWidth);
      const x = (left + right) / 2;
      for (const f of [0.5, 0.3, 0.7, 0.15, 0.85]) {
        const y = top + (bottom - top) * f, hit = document.elementFromPoint(x, y);
        if (hit && (target.contains(hit) || hit === target) && !(pinnedOf(hit) && !target.contains(pinnedOf(hit)))) return { x, y };
      }
      return { x, y: (top + bottom) / 2 };
    };
    if (!el) return { el: de, doc: true, pos: Math.round(scrollY), height: de.scrollHeight, view: innerHeight,
                      ...aim(document.body, { top: 0, bottom: innerHeight, left: 0, right: innerWidth }) };
    return { el, doc: false, pos: Math.round(el.scrollTop), height: el.scrollHeight, view: el.clientHeight, ...aim(el, el.getBoundingClientRect()) };
  };

  // The text on screen, half a screen above and below, without the site's header, nav and footer.
  const CHROME = 'header,nav,footer,[role=banner],[role=navigation],[role=contentinfo],script,style,noscript,template,[aria-hidden=true]';
  const BLOCK = 'p,li,h1,h2,h3,h4,h5,h6,tr,td,th,dd,dt,blockquote,pre,figcaption,div,section,article,label';
  const screenText = (limit) => {
    const band = innerHeight / 2, lines = [], skip = new WeakMap();
    let line = '', block = null, size = 0, above = false, below = false;
    const flush = () => { const t = line.replace(/\s+/g, ' ').trim(); if (t && t !== lines[lines.length - 1] && !/^Skip to /.test(t)) { lines.push(t); size += t.length + 1; } line = ''; };
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
    while (walker.nextNode() && size < limit) {
      const node = walker.currentNode, text = node.nodeValue.replace(ZW, '');
      if (!text.trim()) continue;
      const p = node.parentElement;
      if (!p) continue;
      if (!skip.has(p)) skip.set(p, !!p.closest(CHROME) || (!!pinnedOf(p) && layerOf(p) === -1));
      if (skip.get(p)) continue;
      const r = p.getBoundingClientRect();
      if (!r.width && !r.height) continue;
      if (r.bottom < -band) { above = true; continue; }
      if (r.top > innerHeight + band) { below = true; continue; }
      const b = p.closest(BLOCK);
      if (b !== block) { flush(); block = b; }
      line += (line ? ' ' : '') + text;
    }
    flush();
    if (size >= limit) below = true;
    return { text: lines.join('\n').slice(0, limit), above, below };
  };

  // Pinned chrome: something fixed or sticky that is not most of the screen (a big fixed shell is the app itself, and a
  // dialog is a layer). Memoised per element: getComputedStyle up every ancestor of every text node would be slow.
  const pinMemo = new Map();
  const pinnedOf = (el) => {
    const path = [];
    let found = null;
    for (let e = el; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
      if (pinMemo.has(e)) { found = pinMemo.get(e); break; }
      path.push(e);
      const p = getComputedStyle(e).position;
      if (p === 'fixed' || p === 'sticky') {
        const r = e.getBoundingClientRect();
        if (r.width * r.height < 0.5 * innerWidth * innerHeight) { found = e; break; }
      }
    }
    for (const e of path) pinMemo.set(e, found);
    return found;
  };

  // Covered: the point a click would land on belongs to pinned chrome (a cookie bar, a chat bubble, a sticky header) that
  // does not contain the control. Clicking it would hit the bar instead and time out.
  const coveredByPinned = (el) => {
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return false;
    const root = el.getRootNode();
    const hit = (root.elementFromPoint ? root : document).elementFromPoint(x, y);
    if (!hit || el.contains(hit) || hit.contains(el)) return false;
    const pin = pinnedOf(hit);
    return !!pin && !pin.contains(el) && layerOf(hit) === -1;
  };

  // Every control a person could use right now, in page order, without nested duplicates.
  const controls = (offscreen = false) => {
    const out = [], named = new Map();
    for (const el of deepAll(SEL)) {
      // offscreen: what a click by name can scroll to (below the fold, or on screen but covered by pinned chrome)
      if (offscreen ? !shown(el) || (onScreen(el) && !coveredByPinned(el)) : !onScreen(el) || coveredByLayer(el) || coveredByPinned(el)) continue;
      const label = nameOf(el).slice(0, 80);
      const up = el.parentElement && el.parentElement.closest(SEL);
      if (up && named.has(up) && named.get(up) === label) continue;  // a role=button inside a link, same name
      named.set(el, label);
      out.push({ el, label, role: roleOf(el), layer: layerOf(el) });
    }
    return out;
  };
"""

SNAPSHOT_JS = (
    # arg: the element cap, or {limit, base, text} for a child frame (numbers continue after the page's, `text` caps its text)
    "(arg) => {\n  const limit = typeof arg === 'number' ? arg : arg.limit, base = (arg && arg.base) || 0;\n"
    "  const textCap = (arg && arg.text) || 5000;\n"
    + PRELUDE
    + r"""
  document.querySelectorAll('[data-sx]').forEach(e => e.removeAttribute('data-sx'));
  deepAll('[data-sx]').forEach(e => e.removeAttribute('data-sx'));
  // Accessibility skip links (LinkedIn has seven) are for keyboards, never what she needs: they topped every listing.
  const all = controls().filter(c => !/^(skip to |close jump menu$)/i.test(c.label));
  // Topmost layer first, then the page; inside each, page order. The cap applies after, so a menu always fits.
  const rank = c => (c.layer === -1 ? layers.length : c.layer);
  const ordered = all.map((c, i) => ({ ...c, i })).sort((a, b) => rank(a) - rank(b) || a.i - b.i).slice(0, limit);

  const stateOf = (el, role) => {
    const tag = el.tagName.toLowerCase(), type = el.type || '', bits = [];
    if (tag === 'select') bits.push('selected: ' + JSON.stringify((el.selectedOptions[0] || {}).text || '') + ' of ' + JSON.stringify([...el.options].map(o => o.text).slice(0, 20)));
    else if (type === 'checkbox' || type === 'radio') bits.push(el.checked ? 'checked' : 'not checked');
    else if (type === 'password') bits.push(el.value ? 'filled (' + el.value.length + ' chars)' : 'empty');
    else if (isField(el) && type !== 'submit' && type !== 'button') bits.push(el.value ? 'value: ' + JSON.stringify(el.value.slice(0, 80)) : 'empty');
    else if (el.isContentEditable) bits.push(clean(el.innerText) ? 'value: ' + JSON.stringify(clean(el.innerText).slice(0, 80)) : 'empty');
    const a = (k) => el.getAttribute(k);
    if (a('aria-checked') && !isField(el)) bits.push(a('aria-checked') === 'true' ? 'checked' : a('aria-checked') === 'mixed' ? 'partly checked' : 'not checked');
    if (a('aria-pressed') === 'true') bits.push('pressed');
    if (a('aria-selected') === 'true') bits.push('selected');
    if (a('aria-current') && a('aria-current') !== 'false') bits.push('current');
    if (a('aria-expanded')) bits.push(a('aria-expanded') === 'true' ? 'expanded' : 'collapsed');
    const pop = a('aria-haspopup');
    if (pop && pop !== 'false' && a('aria-expanded') !== 'true') bits.push('opens a ' + (pop === 'true' ? 'menu' : pop));
    if (el.disabled || a('aria-disabled') === 'true') bits.push('disabled');
    return bits.join(', ');
  };

  // A link without its tracking: same-site links as a path, query keys that only say where a click came from dropped.
  // Generic, not per site (docs/42): Facebook's __cft__/__tn__/referral_*, LinkedIn's trk, Google's utm_*/ved/ei, ...
  const TRACK = /^(utm_|ref$|ref_|refid$|referr|fbclid$|gclid$|dclid$|msclkid$|igshid$|mc_|__cft__|__tn__|trk|tracking|_encoding$|si$|spm$|ved$|ei$|sca_|_hs|mkt_|ncid$|cmpid$|campaign)/i;
  const canon = (raw) => {
    if (!raw) return '';
    const base = /^https?:/.test(location.href) ? location.href : 'http://page.invalid/';  // about:blank, data: pages
    let u;
    try { u = new URL(raw, base); } catch (e) { return raw; }
    if (!/^https?:$/.test(u.protocol)) return raw;
    for (const k of [...u.searchParams.keys()]) if (TRACK.test(k)) u.searchParams.delete(k);
    const q = u.searchParams.toString();
    return (u.origin === new URL(base).origin ? '' : u.origin) + u.pathname + (q ? '?' + q : '');
  };

  const elements = ordered.map((c, k) => {
    const n = base + k + 1, el = c.el, tag = el.tagName.toLowerCase();
    el.setAttribute('data-sx', n);
    return { n, tag, type: el.type && tag === 'input' ? el.type : '', role: c.role, label: c.label, state: stateOf(el, c.role),
             href: tag === 'a' ? canon(el.getAttribute('href') || '').slice(0, 100) : '', target: tag === 'a' ? (el.target || '') : '',
             layer: c.layer };
  });

  // Items: the repeated cards of a list page (search results, listings, a feed), found by shape, not by site (docs/42).
  // Links whose path has an id in the same place (/marketplace/item/:id/, /jobs/view/:id, /dp/:id, /watch?v=:id) and that
  // repeat 4+ times on and near the screen are one list; each card is the largest box around its link that holds no other
  // card, and its text (title, price, place) is what she would read. Without such links, repeated <article>s are the cards.
  const near = (el) => { const r = el.getBoundingClientRect(); return r.bottom > -innerHeight / 2 && r.top < innerHeight * 1.5; };
  // An id in a path segment: 3+ digits in a row, or a long hex/uuid. A query value may also be a short mixed id (YouTube's
  // v=dQw4w9WgXcQ); in a path that rule took usernames with a digit for ids (GitHub trending, docs/42).
  const isId = (s) => /\d{3,}/.test(s) || /^[0-9a-f-]{16,}$/i.test(s);
  const isQueryId = (s) => isId(s) || (/^[A-Za-z0-9_-]{8,16}$/.test(s) && /\d/.test(s) && /[A-Za-z]/.test(s));
  // [shape, key]: the shape groups cards of one list; the key names one card (an id in the query keeps only that param).
  const shapeOf = (href) => {
    const [path, query] = href.split('?');
    const segs = path.split('/').map(s => isId(s) ? ':id' : (s.length >= 16 && (s.match(/-/g) || []).length >= 2 ? ':slug' : s));
    const shape = segs.join('/');
    if (shape.includes(':id')) return [shape, path];
    if (!query) return ['', ''];
    const ids = query.split('&').map(p => p.split('=')).filter(([, v]) => v && isQueryId(decodeURIComponent(v)));
    if (!ids.length) return ['', ''];
    return [shape + '?' + ids.map(([k]) => k + '=:id').sort().join('&'), path + '?' + ids.map(([k, v]) => k + '=' + v).join('&')];
  };
  const here = canon(location.href);
  const groups = new Map();
  for (const a of deepAll('a[href]')) {
    if (unreachable(a) || !shown(a) || !near(a)) continue;
    const href = canon(a.getAttribute('href') || '');
    if (!href || href === here || href.startsWith('#')) continue;
    const [shape, key] = shapeOf(href);
    if (!shape) continue;
    if (!groups.has(shape)) groups.set(shape, new Map());
    const g = groups.get(shape);
    if (!g.has(key)) g.set(key, a);
  }
  const lists = [...groups.values()].filter(g => g.size >= 4).sort((x, y) => y.size - x.size).slice(0, 2);
  const cardOf = (a, own) => {
    let card = a;
    for (let up = a.parentElement, i = 0; up && up !== document.body && i < 8; up = up.parentElement, i++) {
      let others = 0;
      for (const k of own.keys()) if (own.get(k) !== a && up.contains(own.get(k))) { others++; break; }
      if (others) break;
      card = up;
    }
    return card;
  };
  const items = [];
  for (const g of lists) {
    for (const [key, a] of g) {
      if (items.length >= 60) break;
      const name = nameOf(a), body = clean(cardOf(a, g).innerText);
      const text = body.length > name.length && !name.includes(body) ? (body.includes(name) ? body : name + ' · ' + body) : name;
      if (!text) continue;
      items.push({ key, name: text.slice(0, 240), n: Number(a.getAttribute('data-sx')) || 0 });
    }
  }
  if (!items.length) {
    const cards = deepAll('article, [role=article]').filter(el => !unreachable(el) && shown(el) && near(el))
      .filter(el => !el.parentElement || !el.parentElement.closest('article, [role=article]'));
    if (cards.length >= 3) {
      for (const el of cards.slice(0, 40)) {
        const text = clean(el.innerText);
        if (!text) continue;
        const link = [...el.querySelectorAll('a[href]')].map(x => shapeOf(canon(x.getAttribute('href') || ''))).find(([sh]) => sh);
        items.push({ key: link ? link[1] : 'text:' + text.slice(0, 80), name: text.slice(0, 240), n: 0 });
      }
    }
  }

  const kindOf = (el) => {
    const r = el.getAttribute('role');
    return r === 'menu' ? 'menu' : r === 'listbox' ? 'list' : 'dialog';
  };
  const layerInfo = layers.slice(0, 4).map((el, i) => ({
    i, kind: kindOf(el),
    label: clean(el.getAttribute('aria-label') || (el.getAttribute('aria-labelledby') ? byIds(el.getAttribute('aria-labelledby')) : '')).slice(0, 80),
    text: clean(el.innerText).slice(0, 1500),
  }));

  let f = document.activeElement;
  while (f && f.shadowRoot && f.shadowRoot.activeElement) f = f.shadowRoot.activeElement;
  let focused = null;
  if (f && f !== document.body && f !== document.documentElement) {
    focused = { n: Number(f.getAttribute('data-sx')) || 0, role: roleOf(f), label: nameOf(f).slice(0, 80) };
  }

  const top = layerInfo.find(l => l.kind === 'dialog');
  const s = scroller(), seen = screenText(textCap);
  return {
    elements, items, layers: layerInfo, focused, total: all.length,
    dialog: top ? top.text : '',
    text: seen.text, above: seen.above, below: seen.below,
    scrollY: s.pos, height: s.height, view: s.view, inner: !s.doc,
  };
}
"""
)

# Where to point the wheel and where the scroller is now; the engine checks the position moved and falls back to scrollBy.
SCROLL_JS = (
    "(dy) => {\n"
    + PRELUDE
    + r"""
  const s = scroller();
  if (dy) {
    if (s.doc) window.scrollBy({ top: dy, behavior: 'instant' }); else s.el.scrollBy({ top: dy, behavior: 'instant' });
    const after = s.doc ? Math.round(scrollY) : Math.round(s.el.scrollTop);
    return { ...s, el: undefined, before: s.pos, pos: after };
  }
  return { ...s, el: undefined };
}
"""
)

# Find one control by its visible name (and optionally its role), mark it with data-sxq, and say what it is.
# Exact name beats whole-word match; inside the topmost layer beats the page. Two equally good matches are refused
# rather than guessed (a feed has twenty "Like" buttons). Last resort: an element whose own text is exactly the name,
# for click handlers on plain divs with no role at all.
FIND_JS = (
    "(q) => {\n"
    + PRELUDE
    + r"""
  deepAll('[data-sxq]').forEach(e => e.removeAttribute('data-sxq'));
  const want = clean(q.name).toLowerCase();
  if (!want) return { ok: false, error: 'empty name' };
  const esc = want.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const word = new RegExp('(^|[^\\p{L}\\p{N}])' + esc + '($|[^\\p{L}\\p{N}])', 'u');
  const skip = clean(q.skip || '').toLowerCase();
  const kept = (l) => !skip || !l.includes(skip);  // skip="no reaction": only the posts still reacted to
  const okRole = (r) => !q.role || r === q.role || (q.role === 'button' && r === 'menuitem') || (q.role === 'textbox' && r === 'searchbox');
  const rank = c => (c.layer === -1 ? layers.length : c.layer);
  const scored = [];
  controls().forEach((c, i) => {
    if (!okRole(c.role)) return;
    const l = c.label.toLowerCase();
    const tier = !kept(l) ? -1 : l === want ? 0 : word.test(l) ? 1 : -1;
    if (tier >= 0) scored.push({ ...c, i, tier });
  });
  scored.sort((a, b) => a.tier - b.tier || rank(a) - rank(b) || a.i - b.i);
  const pick = (el, label, role, how) => {
    el.setAttribute('data-sxq', '1');
    return { ok: true, label, role, how, n: Number(el.getAttribute('data-sx')) || 0 };
  };
  if (scored.length) {
    const best = scored[0], tied = scored.filter(s => s.tier === best.tier && rank(s) === rank(best));
    if (tied.length > 1 && !(q.nth >= 1)) {
      return { ok: false, error: 'ambiguous',
               matches: tied.slice(0, 8).map(s => ({ n: Number(s.el.getAttribute('data-sx')) || 0, role: s.role, label: s.label })),
               count: tied.length };
    }
    const chosen = q.nth >= 1 ? tied[Math.min(q.nth, tied.length) - 1] : best;
    return pick(chosen.el, chosen.label, chosen.role, 'name');
  }
  if (!q.role) {
    const hits = deepAll('body *').filter(el => onScreen(el) && !coveredByLayer(el) && clean(el.innerText).toLowerCase() === want
                                            && ![...el.children].some(ch => clean(ch.innerText).toLowerCase() === want));
    hits.sort((a, b) => (layerOf(a) === -1 ? 99 : layerOf(a)) - (layerOf(b) === -1 ? 99 : layerOf(b)));
    if (hits.length) return pick(hits[0], clean(hits[0].innerText).slice(0, 80), roleOf(hits[0]), 'text');
  }
  // Not on screen: a control further down (or up) the page. Scroll it to the middle and use it, so naming a button
  // below the fold costs one call instead of a scroll, a look and a click.
  const far = [];
  controls(true).forEach((c, i) => {
    if (!okRole(c.role)) return;
    const l = c.label.toLowerCase();
    const tier = !kept(l) ? -1 : l === want ? 0 : word.test(l) ? 1 : -1;
    if (tier >= 0) far.push({ ...c, i, tier });
  });
  if (far.length) {
    const tierBest = Math.min(...far.map(f => f.tier)), tied = far.filter(f => f.tier === tierBest);
    if (tied.length > 1 && !(q.nth >= 1)) {
      return { ok: false, error: 'ambiguous', offscreen: true,
               matches: tied.slice(0, 8).map(s => ({ n: 0, role: s.role, label: s.label })), count: tied.length };
    }
    const chosen = q.nth >= 1 ? tied[Math.min(q.nth, tied.length) - 1] : tied[0];
    chosen.el.scrollIntoView({ block: 'center', behavior: 'instant' });
    return pick(chosen.el, chosen.label, chosen.role, 'scrolled');
  }
  return { ok: false, error: 'not found' };
}
"""
)
