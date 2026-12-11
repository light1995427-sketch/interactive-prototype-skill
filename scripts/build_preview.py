#!/usr/bin/env python3
"""根据 frames.json + interactions.json 生成可交互 preview.html。

用法: python3 build_preview.py <导出包目录>
产物: <导出包目录>/preview/preview.html（截图 base64 内嵌，单文件可拷贝演示）
"""
import base64
import json
import os
import struct
import sys
from collections import defaultdict

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ - 交互预览</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  html, body { height: 100%; background: #1a1b1e; font-family: -apple-system, "PingFang SC", sans-serif; }
  body { display: flex; flex-direction: column; overflow: hidden; }
  #toolbar {
    height: 44px; flex: none; display: flex; align-items: center; gap: 8px;
    padding: 0 12px; background: #24252a; color: #ddd; font-size: 13px;
    border-bottom: 1px solid #333; user-select: none;
  }
  #toolbar button {
    background: #33343a; color: #ddd; border: none; border-radius: 6px;
    padding: 5px 10px; font-size: 13px; cursor: pointer;
  }
  #toolbar button:hover { background: #44454d; }
  #toolbar button:disabled { opacity: 0.35; cursor: default; }
  #title { flex: 1; text-align: center; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  #title small { color: #888; margin-left: 6px; }
  #frame-list {
    position: absolute; top: 44px; right: 0; bottom: 0; width: 260px; z-index: 30;
    background: #24252a; border-left: 1px solid #333; overflow-y: auto;
    transform: translateX(100%); transition: transform .2s; padding: 8px;
  }
  #frame-list.open { transform: none; }
  #frame-list .item {
    padding: 8px 10px; border-radius: 6px; color: #ccc; font-size: 13px;
    cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  #frame-list .item:hover { background: #33343a; }
  #frame-list .item.active { background: #3a5ccc; color: #fff; }
  #viewport { flex: 1; position: relative; display: flex; align-items: center; justify-content: center; overflow: hidden; }
  #stage-outer { position: relative; }
  #stage {
    position: absolute; top: 0; left: 0; background: #000; overflow: hidden;
    box-shadow: 0 8px 40px rgba(0,0,0,.6); border-radius: 4px;
    transform-origin: top left;
  }
  #scroll {
    width: 100%; height: 100%; overflow-y: auto; overflow-x: hidden;
    overscroll-behavior: contain; -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
  }
  #scroll::-webkit-scrollbar { width: 0; height: 0; }
  #content { position: relative; }
  #frame-img { display: block; width: 100%; height: 100%; user-select: none; -webkit-user-drag: none; }
  #content-hs, #fixed-top-hs, #fixed-bottom-hs { position: absolute; inset: 0; }
  #fixed-top, #fixed-bottom {
    position: absolute; left: 0; right: 0; overflow: hidden;
    background-repeat: no-repeat; display: none;
  }
  #fixed-top { top: 0; }
  #fixed-bottom { bottom: 0; }
  #fixed-top.shadowed { box-shadow: 0 1px 5px rgba(0,0,0,.12); }
  /* ===== 弹窗叠加层 ===== */
  #overlay {
    position: absolute; top: 0; left: 0; right: 0; bottom: 0;
    z-index: 10; display: none;
  }
  #overlay.active { display: block; }
  #modal-backdrop {
    position: absolute; inset: 0;
    background: rgba(0,0,0,.5);
    animation: fadeIn .18s ease;
  }
  #modal-card {
    position: absolute; overflow: hidden;
    background-repeat: no-repeat;
    box-shadow: 0 8px 32px rgba(0,0,0,.4);
    animation: modalIn .22s cubic-bezier(.2,.8,.2,1);
  }
  #modal-card.center { /* 居中弹窗：flex 居中 */ }
  #modal-card.bottom-sheet { /* 底部弹窗：底部对齐 */ border-radius: 12px 12px 0 0; }
  #modal-card.top-drawer { border-radius: 0 0 12px 12px; }
  #modal-card.side-drawer { border-radius: 12px 0 0 12px; }
  #modal-hs { position: absolute; inset: 0; }
  @keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }
  @keyframes modalIn {
    from { opacity: 0; transform: scale(.94); }
    to { opacity: 1; transform: scale(1); }
  }
  .hotspot { position: absolute; cursor: pointer; border-radius: 4px; }
  .hotspot:hover { background: rgba(80,140,255,.18); }
  body.show-hotspots .hotspot { outline: 1.5px solid rgba(80,140,255,.85); background: rgba(80,140,255,.12); }
  .hotspot.flash { animation: flash .5s ease; }
  @keyframes flash { 0%,100% { background: transparent; } 50% { background: rgba(80,140,255,.35); } }
  #toast {
    position: fixed; left: 50%; bottom: 32px; transform: translateX(-50%);
    background: rgba(0,0,0,.8); color: #fff; padding: 8px 16px; border-radius: 16px;
    font-size: 13px; opacity: 0; transition: opacity .2s; pointer-events: none; z-index: 40;
  }
  #pager { position: absolute; inset: 0; pointer-events: none; z-index: 20; display: none; }
  #pager button {
    position: absolute; top: 50%; left: 0; transform: translateY(-50%);
    width: 48px; height: 48px; padding: 0; border: 1px solid rgba(255,255,255,.16);
    border-radius: 50%; background: rgba(28,30,36,.72); color: #fff;
    cursor: pointer; pointer-events: auto;
    display: flex; align-items: center; justify-content: center;
    box-shadow: 0 8px 24px rgba(0,0,0,.45);
    -webkit-backdrop-filter: blur(10px); backdrop-filter: blur(10px);
    transition: background .18s ease, transform .18s ease, opacity .18s ease, border-color .18s ease;
  }
  #pager button svg { width: 20px; height: 20px; display: block; }
  #pager button:hover:not(:disabled) {
    background: rgba(58,92,204,.95); border-color: rgba(255,255,255,.5);
    transform: translateY(-50%) scale(1.07);
  }
  #pager button:active:not(:disabled) { transform: translateY(-50%) scale(.95); }
  #pager button:disabled { opacity: .2; cursor: default; box-shadow: none; }
</style>
</head>
<body>
<div id="toolbar">
  <button id="btn-back" title="返回 (ESC)">‹ 返回</button>
  <button id="btn-home" title="回到首页">首页</button>
  <div id="title"></div>
  <button id="btn-hotspots" title="显示/隐藏热区">热区</button>
  <button id="btn-list" title="所有页面">页面</button>
</div>
<div id="frame-list"></div>
<div id="viewport"><div id="stage-outer"><div id="stage">
  <div id="scroll"><div id="content">
    <img id="frame-img" draggable="false">
    <div id="content-hs"></div>
  </div></div>
  <div id="fixed-top"><div id="fixed-top-hs"></div></div>
  <div id="fixed-bottom"><div id="fixed-bottom-hs"></div></div>
  <div id="overlay">
    <div id="modal-backdrop"></div>
    <div id="modal-card"><div id="modal-hs"></div></div>
  </div>
</div></div>
<div id="pager">
  <button id="pager-left" title="上一页 (←)" aria-label="上一页">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 5.5 L8 12 L14.5 18.5"/></svg>
  </button>
  <button id="pager-right" title="下一页 (→)" aria-label="下一页">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9.5 5.5 L16 12 L9.5 18.5"/></svg>
  </button>
</div>
</div>
<div id="toast"></div>
<script>
const FRAMES = __FRAMES__;
const INTERACTIONS = __INTERACTIONS__;
const IMAGES = __IMAGES__;
const HOME = __HOME__;

const byId = Object.fromEntries(FRAMES.map(f => [f.id, f]));
// 弹窗帧（kind=modal）不进入翻页序列与页面列表，只能被热区打开
const PAGES = FRAMES.filter(f => f.kind !== 'modal');
const hsByFrame = {};
for (const it of INTERACTIONS) {
  if (!it.action) continue;
  (hsByFrame[it.frame] = hsByFrame[it.frame] || []).push(it);
}

let current = HOME || FRAMES[0].id;
let stack = [];
const scrollMem = {};
let currentScale = 1;

const stageOuter = document.getElementById('stage-outer');
const stage = document.getElementById('stage');
const scroll = document.getElementById('scroll');
const content = document.getElementById('content');
const img = document.getElementById('frame-img');
const contentHs = document.getElementById('content-hs');
const ft = document.getElementById('fixed-top');
const fb = document.getElementById('fixed-bottom');
const ftHs = document.getElementById('fixed-top-hs');
const fbHs = document.getElementById('fixed-bottom-hs');
const titleEl = document.getElementById('title');
const btnBack = document.getElementById('btn-back');
const toastEl = document.getElementById('toast');
const pagerEl = document.getElementById('pager');
const pagerLeft = document.getElementById('pager-left');
const pagerRight = document.getElementById('pager-right');
const viewportEl = document.getElementById('viewport');
const overlay = document.getElementById('overlay');
const modalCard = document.getElementById('modal-card');
const modalHs = document.getElementById('modal-hs');
let toastTimer = null;

function toast(msg) {
  toastEl.textContent = msg;
  toastEl.style.opacity = 1;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.style.opacity = 0, 1200);
}

/* ========== 弹窗叠加渲染 ========== */

// 从 stack 中找最近的 page frame（跳过中间的 modal）作为弹窗底图
function findBasePage() {
  for (let i = stack.length - 1; i >= 0; i--) {
    const s = byId[stack[i]];
    if (s && s.kind !== 'modal') return s;
  }
  return byId[HOME];
}

function showModal(f) {
  const crop = f.crop;
  if (!crop) { hideModal(); return; }

  modalCard.className = f.modalType || 'center';
  modalHs.innerHTML = '';

  // 关键：modal-card 在 #stage 内部，#stage 有 transform: scale(currentScale)，
  // 所以 modal-card 的 left/top/width/height 都必须用设计稿原始坐标（不乘 scale），
  // transform 会自动把视觉尺寸放大。
  // background-size / background-position 也用设计稿坐标，
  // 因为它们也在同一个 transform 下。

  const stageW = f.w, stageH = f.screenH;
  const cardW = crop.w, cardH = crop.h;
  const cardX = crop.x, cardY = crop.y;

  modalCard.style.width = cardW + 'px';
  modalCard.style.height = cardH + 'px';

  // 背景图：Frame 原始截图（w×h 设计稿尺寸）
  // 从中裁出 crop 区域显示在 modal-card 里
  modalCard.style.backgroundImage = 'url("' + IMAGES[f.image] + '")';
  modalCard.style.backgroundSize = f.w + 'px ' + f.h + 'px';
  modalCard.style.backgroundPosition = (-cardX) + 'px ' + (-cardY) + 'px';

  // 弹窗定位（设计稿坐标）
  let posX = cardX, posY = cardY;
  if ((f.modalType || 'center') === 'center') {
    // 居中弹窗：优先用 crop 自身坐标；偏差太大则强制居中
    const cx = (stageW - cardW) / 2;
    const cy = (stageH - cardH) / 2;
    if (Math.abs(cardX - cx) > 40) posX = cx;
    if (Math.abs(cardY - cy) > 40) posY = cy;
  } else if (f.modalType === 'bottom-sheet') {
    posX = 0;
    posY = stageH - cardH;
  } else if (f.modalType === 'top-drawer') {
    posX = 0;
    posY = 0;
  } else if (f.modalType === 'side-drawer') {
    posX = stageW - cardW;
    posY = 0;
  }
  modalCard.style.left = posX + 'px';
  modalCard.style.top = posY + 'px';

  // 渲染弹窗内的 hotspots（坐标已是 crop 内的局部坐标）
  for (const it of (hsByFrame[f.id] || [])) {
    modalHs.appendChild(makeHotspot(it, 0));
  }
  overlay.classList.add('active');
}

function hideModal() {
  overlay.classList.remove('active');
  modalHs.innerHTML = '';
}

/* ========== 核心渲染 ========== */

function render(animate) {
  const f = byId[current];
  const isModal = f.kind === 'modal';

  if (isModal) {
    // ===== 弹窗叠加渲染：底图不动，overlay 盖上去 =====
    const base = findBasePage();
    // 底图 page 的 img 切换（只有变了才换，避免闪烁）
    if (img.src !== IMAGES[base.image]) {
      img.src = IMAGES[base.image];
    }
    content.style.width = base.w + 'px';
    content.style.height = base.h + 'px';
    // 清除底图的 hotspots（modal 打开后底图不可点）
    contentHs.innerHTML = '';
    ftHs.innerHTML = '';
    fbHs.innerHTML = '';
    ft.style.display = 'none';
    fb.style.display = 'none';
    scroll.scrollTop = scrollMem[base.id] || 0;
    // 设置 stage 尺寸为底图 page 的尺寸
    stage.style.width = base.w + 'px';
    stage.style.height = base.screenH + 'px';
    stageOuter.style.width = (base.w * currentScale) + 'px';
    stageOuter.style.height = (base.screenH * currentScale) + 'px';

    showModal(f);

    titleEl.innerHTML = f.name + ' <small>· 弹窗</small>';
    btnBack.disabled = stack.length === 0;
    pagerEl.style.display = 'none';
  } else {
    // ===== 正常 page 渲染 =====
    hideModal();
    const idx = PAGES.indexOf(f);
    const scrollable = f.h > f.screenH + 4;

    content.style.width = f.w + 'px';
    content.style.height = f.h + 'px';
    img.src = IMAGES[f.image];
    img.classList.remove('fade');
    if (animate) { void img.offsetWidth; img.classList.add('fade'); }

    titleEl.innerHTML = f.name + ' <small>'
      + ((idx + 1) + ' / ' + PAGES.length)
      + (scrollable ? ' · 可滚动' : '') + '</small>';
    btnBack.disabled = stack.length === 0;

    contentHs.innerHTML = '';
    ftHs.innerHTML = '';
    fbHs.innerHTML = '';
    ft.style.display = 'none';
    fb.style.display = 'none';

    if (scrollable && f.fixedTop > 0) {
      ft.style.display = 'block';
      ft.style.height = f.fixedTop + 'px';
      ft.style.backgroundImage = 'url("' + IMAGES[f.image] + '")';
      ft.style.backgroundSize = f.w + 'px ' + f.h + 'px';
      ft.style.backgroundPosition = '0 0';
    }
    if (scrollable && f.fixedBottom > 0) {
      fb.style.display = 'block';
      fb.style.height = f.fixedBottom + 'px';
      fb.style.backgroundImage = 'url("' + IMAGES[f.image] + '")';
      fb.style.backgroundSize = f.w + 'px ' + f.h + 'px';
      fb.style.backgroundPosition = '0 ' + -(f.h - f.fixedBottom) + 'px';
    }

    for (const it of (hsByFrame[current] || [])) {
      const cy = it.rect[1] + it.rect[3] / 2;
      if (scrollable && f.fixedTop > 0 && cy < f.fixedTop) {
        ftHs.appendChild(makeHotspot(it, 0));
      } else if (scrollable && f.fixedBottom > 0 && cy > f.h - f.fixedBottom) {
        fbHs.appendChild(makeHotspot(it, -(f.h - f.fixedBottom)));
      } else {
        contentHs.appendChild(makeHotspot(it, 0));
      }
    }

    scroll.scrollTop = scrollMem[current] || 0;
    updateTopShadow();
    updatePager();
    document.querySelectorAll('#frame-list .item').forEach((el, i) =>
      el.classList.toggle('active', PAGES[i].id === current));
  }
  fit();
}

function fit() {
  // scale 以底图 page 的尺寸为基准（modal 时底图不动）
  const f = byId[current];
  const baseFrame = (f.kind === 'modal') ? findBasePage() : f;
  const vw = document.getElementById('viewport').clientWidth - 32;
  const vh = document.getElementById('viewport').clientHeight - 32;
  const scale = Math.min(vw / baseFrame.w, vh / baseFrame.screenH, 2);
  currentScale = scale;
  stageOuter.style.width = baseFrame.w * scale + 'px';
  stageOuter.style.height = baseFrame.screenH * scale + 'px';
  stage.style.width = baseFrame.w + 'px';
  stage.style.height = baseFrame.screenH + 'px';
  stage.style.transform = 'scale(' + scale + ')';
  // modal 打开时重新定位弹窗（缩放变了）
  if (f.kind === 'modal') showModal(f);
  positionPager();
}

function makeHotspot(it, y) {
  const d = document.createElement('div');
  d.className = 'hotspot';
  d.title = it.label;
  d.style.left = it.rect[0] + 'px';
  // y 是额外偏移量（容器相对 stage 的位移），不是直接覆盖 rect[1]
  d.style.top = (it.rect[1] + y) + 'px';
  d.style.width = it.rect[2] + 'px';
  d.style.height = it.rect[3] + 'px';
  d.addEventListener('click', (e) => { e.stopPropagation(); act(it); });
  return d;
}

function updateTopShadow() {
  ft.classList.toggle('shadowed', scroll.scrollTop > 0 && ft.style.display === 'block');
}

function act(it) {
  if (it.action === 'goto') {
    stack.push(current);
    current = it.target;
    render(true);
  } else if (it.action === 'swap') {
    current = it.target;
    render(false);
  } else if (it.action === 'back') {
    goBack();
  }
}

function goBack() {
  if (stack.length) { current = stack.pop(); render(true); }
}

// 当前页没有任何有效热区（页面之间没有可推断的跳转关系）时，
// 在画板左右显示上一页/下一页按钮，避免为了"能点"而把标题等文字做成假热区
function updatePager() {
  const f = byId[current];
  if (f.kind === 'modal') { pagerEl.style.display = 'none'; return; }
  const hasHotspots = (hsByFrame[current] || []).length > 0;
  const idx = PAGES.indexOf(f);
  pagerEl.style.display = hasHotspots ? 'none' : 'block';
  pagerLeft.disabled = idx <= 0;
  pagerRight.disabled = idx >= PAGES.length - 1;
  positionPager();
}

// 让箭头紧贴画板左右两侧（距画板 20px），而不是贴预览窗口边缘
function positionPager() {
  const vr = viewportEl.getBoundingClientRect();
  const sr = stageOuter.getBoundingClientRect();
  const size = 48, gap = 20, min = 12;
  pagerLeft.style.left = Math.max(min, sr.left - vr.left - size - gap) + 'px';
  pagerRight.style.left = Math.min(vr.width - size - min, sr.right - vr.left + gap) + 'px';
}

function paginate(delta) {
  const idx = PAGES.indexOf(byId[current]) + delta;
  if (idx < 0 || idx >= PAGES.length) return;
  stack = [];
  current = PAGES[idx].id;
  render(true);
}

function flashHotspots() {
  const hs = document.querySelectorAll('.hotspot');
  if (!hs.length) { toast('当前页没有可交互热区'); return; }
  hs.forEach(h => { h.classList.remove('flash'); void h.offsetWidth; h.classList.add('flash'); });
}

scroll.addEventListener('scroll', () => {
  const f = byId[current];
  if (f.kind !== 'modal') scrollMem[current] = scroll.scrollTop;
  updateTopShadow();
});

btnBack.addEventListener('click', goBack);
pagerLeft.addEventListener('click', () => paginate(-1));
pagerRight.addEventListener('click', () => paginate(1));
document.getElementById('btn-home').addEventListener('click', () => {
  if (current !== HOME) { stack = []; current = HOME; render(true); }
});
document.getElementById('btn-hotspots').addEventListener('click', () =>
  document.body.classList.toggle('show-hotspots'));
document.getElementById('btn-list').addEventListener('click', () =>
  document.getElementById('frame-list').classList.toggle('open'));
stage.addEventListener('click', flashHotspots);

const listEl = document.getElementById('frame-list');
PAGES.forEach(f => {
  const d = document.createElement('div');
  d.className = 'item';
  d.textContent = f.name;
  d.addEventListener('click', () => {
    stack = [];
    current = f.id;
    render(true);
    listEl.classList.remove('open');
  });
  listEl.appendChild(d);
});

document.addEventListener('keydown', (e) => {
  const f = byId[current];
  if (e.key === 'Escape') { goBack(); return; }
  if (f.kind === 'modal') return;  // 弹窗帧只用 ESC 返回
  const idx = PAGES.indexOf(f);
  if (e.key === 'ArrowRight' && idx < PAGES.length - 1) { stack = []; current = PAGES[idx + 1].id; render(true); }
  else if (e.key === 'ArrowLeft' && idx > 0) { stack = []; current = PAGES[idx - 1].id; render(true); }
  else if (e.key === 'PageDown') { e.preventDefault(); scroll.scrollTop += byId[current].screenH * 0.82; }
  else if (e.key === 'PageUp') { e.preventDefault(); scroll.scrollTop -= byId[current].screenH * 0.82; }
});
window.addEventListener('resize', () => {
  const f = byId[current];
  fit();
  if (f.kind === 'modal') showModal(f);
});

render(false);
</script>
</body>
</html>
"""


def resolve_modal_frames(frames):
    """展开 kind=modal + sameImageAs 的弹窗帧：宽高与截图取自被引用的页面帧。

    弹窗在不同页面打开后往往走向不同目标，靠 sameImageAs 复用同一张截图建多个逻辑帧，
    既不用往 frames.json 里复制整份截图，也不会在页面列表里出现重复项。
    """
    by_id = {f["id"]: f for f in frames}
    out = []
    for f in frames:
        src_id = f.get("sameImageAs")
        merged = dict(f)
        if src_id:
            src = by_id.get(src_id)
            if not src:
                print(f"警告: 帧 {f['id']} 的 sameImageAs={src_id} 不存在，已跳过该帧", file=sys.stderr)
                continue
            merged = {**src, **f}
            merged["w"] = f.get("w", src["w"])
            merged["h"] = f.get("h", src["h"])
            merged["image"] = src["image"]
            merged["kind"] = f.get("kind") or "modal"
        merged["kind"] = merged.get("kind") or "page"
        if merged["kind"] not in ("page", "modal"):
            print(f"警告: 帧 {f['id']} 的 kind={merged['kind']} 不合法，已按 page 处理", file=sys.stderr)
            merged["kind"] = "page"
        out.append(merged)
    return out


def prepare_frames(frames, layout):
    """合并 layout 覆盖，计算每帧的单屏高度与固定区。"""
    screen_h = layout.get("screenHeight") or 0
    overrides = layout.get("frames") or {}
    out = []
    for f in frames:
        fh = f["h"]
        sh = min(fh, screen_h) if screen_h else fh
        ov = overrides.get(f["id"], {})
        fixed_top = 0
        fixed_bottom = 0
        if fh > sh + 4:
            fixed_top = ov.get("fixedTop", f.get("fixedTop", 0)) or 0
            fixed_bottom = ov.get("fixedBottom", f.get("fixedBottom", 0)) or 0
            total = fixed_top + fixed_bottom
            if total >= sh - 40:
                print(f"警告: {f['name']} 固定区合计 {total} 超过屏高 {sh}，已跳过固定", file=sys.stderr)
                fixed_top = fixed_bottom = 0
        entry = {
            "id": f["id"],
            "name": f["name"],
            "kind": f.get("kind") or "page",
            "w": f["w"],
            "h": fh,
            "screenH": sh,
            "fixedTop": fixed_top,
            "fixedBottom": fixed_bottom,
            "image": f["image"],
        }
        # 弹窗帧额外字段
        if entry["kind"] == "modal":
            entry["modalType"] = f.get("modalType") or "center"
            if f.get("crop"):
                entry["crop"] = f["crop"]
        out.append(entry)
    return out, screen_h


def png_size(path):
    """读 PNG 头部取像素宽高，不依赖第三方库。"""
    with open(path, "rb") as fp:
        head = fp.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def suggest_image(frame, prev_dir):
    """为比例不符的帧找一个比例匹配的候选截图（优先 nodeId 同名切图）。"""
    data_dir = os.path.join(os.path.dirname(prev_dir), "data")
    root = os.path.dirname(prev_dir)
    expected = frame["w"] / frame["h"]

    def ratio_of(p):
        size = png_size(p)
        if not size or not size[1]:
            return None
        return size[0] / size[1]

    preferred = os.path.join(data_dir, frame["id"].replace(":", "-") + ".png")
    if os.path.isfile(preferred):
        r = ratio_of(preferred)
        if r and abs(r - expected) / expected <= 0.02:
            size = png_size(preferred)
            return os.path.relpath(preferred, root), size[0], size[1]

    best = None
    for d in (data_dir, os.path.join(data_dir, "exports")):
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if not name.lower().endswith(".png"):
                continue
            p = os.path.join(d, name)
            r = ratio_of(p)
            if not r:
                continue
            diff = abs(r - expected) / expected
            if diff <= 0.015 and (best is None or diff < best[0]):
                size = png_size(p)
                best = (diff, os.path.relpath(p, root), size[0], size[1])
    return best[1:] if best else None


def check_images(frames, prev_dir):
    """校验截图宽高比与画板是否一致：不一致会导致整页被拉伸/压扁。"""
    issues = 0
    for f in frames:
        rel = f.get("image") or ""
        if not rel or rel.startswith("data:"):
            continue
        path = os.path.normpath(os.path.join(prev_dir, rel))
        if not os.path.isfile(path):
            print(f"警告: 「{f['name']}」截图不存在: {rel}", file=sys.stderr)
            issues += 1
            continue
        size = png_size(path)
        if not size or not size[1] or not f["h"]:
            continue
        iw, ih = size
        expected = f["w"] / f["h"]
        real = iw / ih
        if abs(real - expected) / expected <= 0.02:
            continue
        issues += 1
        print(f"警告: 「{f['name']}」截图比例 {real:.3f} 与画板比例 {expected:.3f} 不一致"
              f"（画板 {f['w']}x{f['h']}，截图 {iw}x{ih}），画面会被拉伸/压扁", file=sys.stderr)
        cand = suggest_image(f, prev_dir)
        if cand:
            print(f"  建议改用 {cand[0]}（{cand[1]}x{cand[2]}，比例匹配）", file=sys.stderr)
        else:
            print("  该帧没有比例匹配的候选截图，请检查 frames.json 的 image/w/h 是否正确",
                  file=sys.stderr)
    return issues


def inline_images(out_frames, prev_dir):
    """把每帧截图读成 base64 data URI 去重存放，帧里只保留 IMAGES 的下标。"""
    cache = {}
    images = []
    total = 0
    for f in out_frames:
        rel = f.get("image")
        if not rel or isinstance(rel, int):
            continue
        if rel.startswith("data:"):
            key = rel
            path = None
        else:
            path = os.path.normpath(os.path.join(prev_dir, rel))
            key = path
        if key not in cache:
            with open(path, "rb") as fp:
                data = fp.read()
            cache[key] = len(images)
            images.append("data:image/png;base64," + base64.b64encode(data).decode("ascii"))
            total += len(data)
        f["image"] = cache[key]
    return images, total


def flow_report(out_frames, interactions, home, prev_dir):
    """跳转关系自检：目标缺失、自指、无入口、无出口，并输出 Mermaid 跳转图。"""
    by_id = {f["id"]: f for f in out_frames}
    name = lambda fid: by_id[fid]["name"] if fid in by_id else fid

    bad, loops, edges = [], [], []
    incoming = defaultdict(list)
    outgoing = defaultdict(list)
    for it in interactions:
        if not it.get("action") or it["action"] == "back":
            continue
        tgt = it.get("target")
        if not tgt:
            continue
        if tgt not in by_id:
            bad.append(it)
            continue
        if tgt == it["frame"]:
            loops.append(it)
            continue
        edges.append((it["frame"], tgt, it.get("label") or ""))
        incoming[tgt].append(it["frame"])
        outgoing[it["frame"]].append(tgt)

    pages = [f for f in out_frames if f.get("kind") != "modal"]
    unreachable = [f for f in pages if f["id"] != home and not incoming.get(f["id"])]
    dead_end = [f for f in pages if not outgoing.get(f["id"])]

    for it in bad:
        print(f"错误: {name(it['frame'])} 的「{it.get('label')}」目标帧 {it['target']} 不存在",
              file=sys.stderr)
    for it in loops:
        print(f"警告: {name(it['frame'])} 的「{it.get('label')}」跳向自身", file=sys.stderr)
    if unreachable:
        print("警告: 以下页面没有任何入口（goto/swap 都指不到）: "
              + ", ".join(f["name"] for f in unreachable), file=sys.stderr)
    if dead_end:
        print("警告: 以下页面没有任何出口（没有 goto/swap）: "
              + ", ".join(f["name"] for f in dead_end), file=sys.stderr)

    # 输出 Mermaid 跳转图 + 自检摘要，追加到 parse 已写的 flow.md（不覆盖主流程描述）
    index, lines = {}, []
    for f in out_frames:
        index[f["id"]] = f"n{len(index)}"
        label = f["name"].replace('"', "'")
        shape = ('{"%s"}' if f.get("kind") == "modal" else '["%s"]') % label
        lines.append(f'  {index[f["id"]]}{shape}')
    for src, dst, label in edges:
        lab = label.replace('"', "'")
        lines.append(f'  {index[src]} -->|"{lab}"| {index[dst]}')

    mmd_block = (
        "\n## 📊 跳转图（构建时追加）\n\n"
        "```mermaid\ngraph LR\n" + "\n".join(lines) + "\n```\n\n"
        f"- 页面 {len(pages)} 个，弹窗 {len(out_frames) - len(pages)} 个，跳转 {len(edges)} 条\n"
        f"- 目标缺失 {len(bad)} 条，自指 {len(loops)} 条\n"
        f"- 无入口 {len(unreachable)} 个，无出口 {len(dead_end)} 个\n"
    )
    for f in unreachable:
        mmd_block += f"  - 无入口: {f['name']}\n"
    for f in dead_end:
        mmd_block += f"  - 无出口: {f['name']}\n"

    md = os.path.join(prev_dir, "flow.md")
    existing = ""
    if os.path.exists(md):
        with open(md, "r", encoding="utf-8") as fp:
            existing = fp.read()
    with open(md, "w", encoding="utf-8") as fp:
        fp.write(existing)
        fp.write(mmd_block)
    return bad, loops, unreachable, dead_end, md


def render_html(title, out_frames, interactions, home, images):
    return (HTML_TEMPLATE
            .replace("__TITLE__", title)
            .replace("__FRAMES__", json.dumps(out_frames, ensure_ascii=False))
            .replace("__IMAGES__", json.dumps(images))
            .replace("__INTERACTIONS__", json.dumps(
                [{k: it.get(k) for k in ("frame", "rect", "label", "action", "target")}
                 for it in interactions], ensure_ascii=False))
            .replace("__HOME__", json.dumps(home, ensure_ascii=False)))


def main():
    root = os.path.abspath(sys.argv[1])
    prev_dir = os.path.join(root, "preview")
    frames_path = os.path.join(prev_dir, "frames.json")
    inter_path = os.path.join(prev_dir, "interactions.json")
    for p in (frames_path, inter_path):
        if not os.path.isfile(p):
            sys.exit(f"未找到 {p}，请先运行 parse_handoff.py")

    frames_doc = json.load(open(frames_path, encoding="utf-8"))
    frames_raw = frames_doc["frames"]
    frames = resolve_modal_frames(frames_raw)
    inter_doc = json.load(open(inter_path, encoding="utf-8"))
    interactions = inter_doc["interactions"]
    layout = inter_doc.get("layout") or {}
    home = inter_doc.get("home") or (frames[0]["id"] if frames else None)

    out_frames, screen_h = prepare_frames(frames, layout)
    missing_img = [f["name"] for f in out_frames if not f.get("image")]
    if missing_img:
        sys.exit("以下 Frame 缺少截图，请先补齐: " + ", ".join(missing_img))

    # === 弹窗热区兜底 ===
    # 如果某 modal frame 在 interactions.json 里 0 条，自动从 frames_raw 里
    # 补一份默认 action=back 的条目，保证弹窗打开后里面至少有能点的东西。
    # 关键：frames_raw 里 modal frame 的 hotspots 仍是相对根 Frame 的绝对坐标，
    # 需要减掉 crop.x / crop.y 才能变成弹窗卡片内的局部坐标（和 parse_handoff.py
    # L992-1000 做的二次坐标归零保持一致）。
    by_id_raw = {f["id"]: f for f in frames_raw}
    inter_frames = {it["frame"] for it in interactions}
    added = 0
    for f in out_frames:
        if f.get("kind") != "modal":
            continue
        if f["id"] in inter_frames:
            continue  # 已有交互
        raw = by_id_raw.get(f["id"])
        if not raw:
            continue
        cx, cy = f["crop"]["x"], f["crop"]["y"]
        for hs in raw.get("hotspots", []):
            interactions.append({
                "frame": f["id"],
                "nodeId": hs.get("nodeId", ""),
                # 减 crop 偏移，变成弹窗卡片内的局部坐标
                "rect": [hs["x"] - cx, hs["y"] - cy, hs["w"], hs["h"]],
                "label": hs.get("label", ""),
                "action": "back",
            })
            added += 1
    if added:
        print(f"兜底: 为 {added} 个弹窗热区补了默认 action=back", file=sys.stderr)

    # 先校验截图与画板比例，再内嵌；比例不符会整页拉伸/压扁
    check_images(out_frames, prev_dir)

    title = os.path.basename(root)
    images, raw_bytes = inline_images(out_frames, prev_dir)

    out_path = os.path.join(prev_dir, "preview.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(render_html(title, out_frames, interactions, home, images))
    print(f"已生成 {out_path}（内嵌 {len(images)} 张截图，原始 {raw_bytes / 1048576:.1f} MB，单文件可拷贝演示）")

    pages = [f for f in out_frames if f["kind"] != "modal"]
    modals = [f for f in out_frames if f["kind"] == "modal"]
    scrollable = [f for f in out_frames if f["h"] > f["screenH"] + 4]
    active = sum(1 for it in interactions if it.get("action"))
    print(f"Frame {len(pages)} 页" + (f" + {len(modals)} 弹窗" if modals else "")
          + f", 单屏高度 {screen_h}, 生效热区 {active} 条, 首页: {by_name(out_frames, home)}")
    if scrollable:
        print(f"可滚动画板 {len(scrollable)} 个: " + ", ".join(
            f"{f['name']}({f['h']}px, 顶部固定{f['fixedTop']}/底部固定{f['fixedBottom']})"
            for f in scrollable))

    bad, loops, unreachable, dead_end, md = flow_report(out_frames, interactions, home, prev_dir)
    print(f"跳转自检: 目标缺失 {len(bad)} / 自指 {len(loops)} / 无入口 {len(unreachable)}"
          f" / 无出口 {len(dead_end)} → {os.path.relpath(md, root)}")


def by_name(frames, fid):
    for f in frames:
        if f["id"] == fid:
            return f["name"]
    return fid


if __name__ == "__main__":
    main()
