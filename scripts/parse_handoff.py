#!/usr/bin/env python3
"""解析 Heron Handoff 导出包，生成 frames.json 和 interactions.json 草稿。

用法: python3 parse_handoff.py <导出包目录>
产物: <导出包目录>/preview/frames.json, <导出包目录>/preview/interactions.json
"""
import json
import os
import re
import sys

HOTSPOT_KEYWORDS = [
    "icon", "Icon", "ICON", "按钮", "btn", "Btn",
    "播放", "暂停", "下载", "保存", "搜索", "返回", "关闭",
    "tab", "Tab", "TAB", "导航", "设置", "倍速", "前进", "后退", "卡片",
]
BACK_KEYWORDS = ["返回", "关闭", "arrow-left", "back", "Back"]
# 短标签（tab/按钮文字）与 Frame 名称的常见同义关系，用于提高自动配对命中率
ALIASES = {
    "摘要": ["概览", "内容概览"],
    "概览": ["摘要"],
    "提问": ["对话", "对话页"],
    "对话": ["提问"],
}
# 短标签匹配时跳过的帧：失败/重试/加载态不适合作为 tab 点击目标
FAIL_HINTS = ("失败", "不成功", "重试", "Loading", "loading", "解析中")
STATE_SUFFIX_PAIRS = [
    ("未播放", "播放中"), ("播放中", "未播放"),
    ("下载中", "下载成功"), ("下载成功", "下载中"),
    ("展开", "收起"), ("收起", "展开"),
    ("未开始", "进行中"), ("进行中", "已完成"),
]
MIN_SIZE = 12
MAX_AREA_RATIO = 0.4

# ===== 第 1 层：空间语义分区（iOS app 通用）=====
REGION_TOPBAR = (44, 110)      # y:44~110 Top Bar（返回/关闭）
REGION_CONTENT = (110, 676)    # y:110~676 主内容区
REGION_BOTTOM_TAB = (676, 760) # y:676~760 底部 Tab Bar
REGION_HOME_INDICATOR = (760, 812)
REGION_KEYBOARD = (520, 812)   # 键盘区域（iPhone）

# ===== 第 3 层：颜色语义 =====
CTA_ORANGE_HUE = (0.02, 0.10)  # 橙色（HSL 色相）= 主 CTA
CTA_RED_HUE = (0.95, 1.0)      # 红色/粉红 = 次 CTA / 强调
LINK_BLUE_HUE = (0.55, 0.62)   # 蓝色 = 链接/详情
SUBTLE_GRAY = 0.4              # 亮度 <0.4 且饱和度 <0.1 → 灰色装饰
# 热区精准化：以屏上文字为锚点向上找真实可点击容器，替代按图层名猜节点
TEXT_ANCHOR_MAX_LEN = 24      # 可作为锚点的屏上文字最大长度（超出视为正文段落）
CONTAINER_MAX_W_RATIO = 0.62  # 容器宽不超过帧宽 62%，避免误抓整块内容区
CONTAINER_MAX_H = 190         # 容器高上限，避免误抓内容卡片
CONTAINER_MAX_TEXTS = 4       # 容器内文本条目上限
CONTAINER_MAX_TEXT_LEN = 80   # 容器内文本总长度上限，超过视为内容卡片而非控件
BODY_TEXT_LIMIT = 300         # 容器内文本总长超过该值视为正文段落/长回答，不做热区
DECOR_ICON_MAX = 64           # 无文字图标仅在命中交互语义时保留，且尺寸不超过该值
INTERACTIVE_ICON_KEYWORDS = (
    "返回", "关闭", "搜索", "播放", "暂停", "下载", "上传", "设置",
    "展开", "收起", "前进", "后退", "更多", "back", "Back", "arrow-left", "close", "search",
)
# 固定区检测：全宽锚定在顶部/底部的容器，高度不超过屏高的 35%
FIXED_WIDTH_RATIO = 0.9
ANCHOR_TOL = 2
MAX_FIXED_RATIO = 0.35
SMALL_BAR_RATIO = 0.06
HEADER_HINTS = (
    "状态栏", "status bar", "top bar", "header", "导航", "nav", "标题栏",
    "title bar", "toolbar", "app bar", "appbar", "menu bar",
)
FOOTER_HINTS = (
    "底部", "tabbar", "tab bar", "bottom bar", "bottombar", "输入栏",
    "input bar", "composer", "home indicator", "home bar",
)
# 手机画板宽高比约 2.165 (375x812)，用于推断单屏高度
MOBILE_MAX_WIDTH = 500
PHONE_ASPECT = 2.165
# 弹窗识别关键词（命名启发式）
MODAL_KEYWORDS = (
    "弹窗", "弹层", "对话框", "确认框", "提示框", "选择框",
    "弹窗页", "浮层", "浮动",
    "dialog", "Dialog", "modal", "Modal", "popup", "Popup",
    "sheet", "Sheet", "action sheet", "Action Sheet",
    "drawer", "Drawer", "bottom sheet", "Bottom Sheet",
    "alert", "Alert", "confirm", "Confirm",
)
# 弹窗容器候选节点类型
MODAL_CONTAINER_TYPES = ("FRAME", "INSTANCE", "COMPONENT", "GROUP")
# 弹窗识别阈值
MODAL_MAX_AREA_RATIO = 0.65   # 弹窗容器面积 ≤ 帧面积 65% 才算独立弹窗
MODAL_MIN_W_RATIO = 0.25      # 弹窗容器至少是帧宽的 25%（避免误抓小图标）
MODAL_MAX_W_RATIO = 0.92      # 弹窗容器最多是帧宽的 92%（超过可能是整页而非弹窗）
OVERLAY_MIN_AREA_RATIO = 0.92  # 遮罩层至少覆盖帧面积的 92%


def most_common(values):
    from collections import Counter
    c = Counter(values)
    top = max(c.values())
    return min(v for v, cnt in c.items() if cnt == top)


def infer_screen_height(frames):
    """推断单屏高度。高度有差异时取众数；全一致时按手机宽高比判断是否为长页面。"""
    heights = [f["h"] for f in frames]
    uniq = set(heights)
    if len(uniq) > 1:
        return most_common(heights)
    h = heights[0]
    w = frames[0]["w"]
    if w <= MOBILE_MAX_WIDTH and h > round(w * PHONE_ASPECT) + 8:
        return round(w * PHONE_ASPECT)
    return h


def _name_hint(name, hints):
    low = name.lower()
    return any(k.lower() in low for k in hints)


def detect_fixed_regions(frame_node, screen_h):
    """检测全宽且锚定在 Frame 顶部/底部的固定区高度。返回 (fixed_top, fixed_bottom)。

    只有"页头/页脚语义"的条参与：自身或任一祖先命中 HEADER_HINTS / FOOTER_HINTS。
    顶部从 y≈0 起沿边界层叠展开；底部取锚定底边块的最大高度。
    命名无语义时宁可不固定，也不要把内容区钉住（可用 layout.frames 手工覆盖）。
    """
    fb = frame_node["absoluteBoundingBox"]
    fw, fh = fb["width"], fb["height"]
    cap = screen_h * MAX_FIXED_RATIO
    bars = []  # (y, h, is_header, is_footer)

    def walk(node, header_anc, footer_anc):
        for child in node.get("children", []):
            if child.get("visible") is False:
                continue
            name = child.get("name", "")
            h_in = header_anc or _name_hint(name, HEADER_HINTS)
            f_in = footer_anc or _name_hint(name, FOOTER_HINTS)
            bb = child.get("absoluteBoundingBox")
            if bb:
                y = bb["y"] - fb["y"]
                w = bb["width"]
                h = bb["height"]
                if w >= fw * FIXED_WIDTH_RATIO and 8 <= h <= cap:
                    bars.append((y, h, h_in, f_in))
            walk(child, h_in, f_in)

    walk(frame_node, False, False)

    top_h = 0.0
    progressed = True
    while progressed:
        progressed = False
        for y, h, h_in, _ in bars:
            if not h_in or y + h > cap + ANCHOR_TOL:
                continue
            if top_h == 0:
                if y > ANCHOR_TOL:
                    continue
            elif abs(y - top_h) > ANCHOR_TOL:
                continue
            if y + h > top_h:
                top_h = y + h
                progressed = True

    bottom_h = max([h for y, h, _, f_in in bars
                    if f_in and abs((y + h) - fh) <= ANCHOR_TOL] or [0])
    return top_h, bottom_h


def detect_modal_frame(frame_node, screen_h):
    """检测一个 Frame 是否为弹窗帧，并返回弹窗类型和裁切区域。

    弹窗帧的必要条件（命中任一）：
    A) 命名含弹窗关键词 + 存在合理的弹窗容器
    B) 存在全屏遮罩层 + 遮罩之上有独立弹窗卡片（且面积占比合理）

    Figma 弹窗帧的典型节点树结构（按绘制顺序）：
      1. 页面底层元素（状态栏、top bar、AI对话框等）
      2. RECTANGLE 全屏遮罩层（黑色半透明，覆盖底层元素）
      3. FRAME/INSTANCE 弹窗卡片（容器名通常含 Container/Sheet）

    关键：真正的弹窗卡片在遮罩层"后面"（绘制顺序靠后，视觉上盖在遮罩上面），
    面积通常较大（bottom-sheet 可能全宽、center modal 可能 40-65%），
    且命名常含 Container / sheet / 卡片 / dialog 等。

    返回 None（非弹窗）或 dict:
        kind:       "modal"
        modalType:  "center" | "bottom-sheet" | "top-drawer" | "side-drawer"
        crop:       {"x", "y", "w", "h"}  弹窗卡片在整屏截图中的裁切坐标（相对 Frame）
        nodeId:     弹窗容器节点 id
    """
    fb = frame_node["absoluteBoundingBox"]
    fw, fh = fb["width"], fb["height"]
    frame_area = fw * fh

    # 命名启发：Frame 名含弹窗关键词
    name = frame_node.get("name", "")
    name_hint = _name_hint(name, MODAL_KEYWORDS)

    # 收集直接子节点（过滤不可见，保留绘制顺序）
    children = [c for c in frame_node.get("children", [])
                if c.get("visible") is not False and c.get("absoluteBoundingBox")]

    if not children:
        return None

    # 找出遮罩层（全宽近全高的半透明背景层）
    # 注意：遮罩层绘制顺序靠前，真正的弹窗卡片在它"后面"
    overlay_idx = None
    overlay = None
    for i, c in enumerate(children):
        bb = c["absoluteBoundingBox"]
        area_ratio = (bb["width"] * bb["height"]) / frame_area
        if (bb["width"] >= fw * 0.92 and bb["height"] >= fh * 0.85
                and area_ratio >= OVERLAY_MIN_AREA_RATIO
                and c.get("type") in ("RECTANGLE", "FRAME", "INSTANCE")):
            cname = c.get("name", "").lower()
            if any(k in cname for k in ("状态栏", "status", "top bar", "nav",
                                        "bottom", "tabbar", "home indicator",
                                        "bg", "background")):
                continue
            overlay = c
            overlay_idx = i
            break

    # 弹窗卡片的命名启发（辅助判定）
    CARD_NAME_HINTS = ("container", "sheet", "卡片", "card", "dialog", "modal",
                       "弹窗", "弹层", "选择", "语言", "下载", "保存")

    # 构建候选弹窗容器列表
    candidates = []
    for i, c in enumerate(children):
        if c is overlay:
            continue
        cname = c.get("name", "")
        # 排除固定语义节点
        if (_name_hint(cname, HEADER_HINTS) or _name_hint(cname, FOOTER_HINTS)):
            continue
        # 排除纯装饰元素（形状、图案）
        if c.get("type") in ("ELLIPSE", "VECTOR") and len(cname) <= 16:
            continue

        bb = c["absoluteBoundingBox"]
        cw, ch = bb["width"], bb["height"]
        area_ratio = (cw * ch) / frame_area

        # 面积阈值放宽到 88%：bottom-sheet 可能几乎全宽（全宽 375+高度200+ → 面积 26% 没问题；
        # 但 center modal 如果是 375×800（几乎全屏）→ 86%，也允许）
        if area_ratio < 0.08 or area_ratio > 0.88:
            continue
        # 最小宽度：排除装饰小图标
        if cw < fw * 0.15:
            continue
        # 最小高度：排除单行文字/细线
        if ch < 32:
            continue
        # 容器类型
        if c.get("type") not in MODAL_CONTAINER_TYPES:
            continue

        # 打分：用于排序选择最佳候选
        score = 0
        # 命名启发加分
        if _name_hint(cname.lower(), CARD_NAME_HINTS):
            score += 30
        # 在遮罩层后面 → 加分（绘制顺序靠后 = 视觉上盖在遮罩上面）
        if overlay_idx is not None and i > overlay_idx:
            score += 40
        # 全宽（bottom-sheet 特征）加分
        if cw >= fw * 0.95:
            score += 15
        # 位置合理（不贴顶）
        if bb["y"] > fh * 0.1 or bb["y"] + bb["height"] < fh * 0.9:
            score += 10

        candidates.append((score, area_ratio, c))

    if not candidates:
        return None

    # 按 score 降序选最佳候选
    candidates.sort(key=lambda x: -x[0])
    _, area_ratio, container = candidates[0]

    # ====== 判定是否为弹窗帧（必要条件） ======
    has_overlay = overlay is not None
    if not name_hint and not has_overlay:
        return None

    cbb = container["absoluteBoundingBox"]
    cx = round(cbb["x"] - fb["x"])
    cy = round(cbb["y"] - fb["y"])
    cw = round(cbb["width"])
    ch = round(cbb["height"])

    # 弹窗类型判断
    near_full_w = cw >= fw * 0.9
    near_top = cy <= 8
    near_bottom = (cy + ch) >= fh - 8
    narrow = cw <= fw * 0.5
    near_left = cx <= 8
    near_right = (cx + cw) >= fw - 8

    if near_full_w and near_bottom and ch < fh * 0.85:
        # A. 经典 bottom-sheet：全宽 + 贴底 + 高度合理
        modal_type = "bottom-sheet"
    elif near_full_w and near_top and ch < fh * 0.6:
        modal_type = "top-drawer"
    elif narrow and (near_left or near_right):
        modal_type = "side-drawer"
    elif near_full_w and not near_top and ch < fh * 0.75:
        # B. 非贴底 bottom-sheet：全宽 + 不贴顶 + 高度合理
        # Figma 里不少 bottom-sheet 底部留了键盘/安全区空间，
        # 不会真的贴到 stage 底（比如 051 弹窗底在 y=521，stage 高 812）。
        # 但它是全宽且不贴顶，绝不可能是 center modal（center 有圆角边距，不会全宽）。
        # 判定：全宽 + 不是 center 该有的水平居中窄卡片 → 视为 bottom-sheet。
        modal_type = "bottom-sheet"
    elif narrow and not (near_left or near_right):
        # 窄卡片 + 水平居中 → 典型 center modal
        modal_type = "center"
    else:
        # fallback：全宽但高度大（可能覆盖全页）或不确定 → 保守判 center
        modal_type = "center"

    return {
        "kind": "modal",
        "modalType": modal_type,
        "crop": {"x": cx, "y": cy, "w": cw, "h": ch},
        "nodeId": container["id"],
        "_hasOverlay": has_overlay,
    }


def extract_var(html, varname):
    """从 html 中提取 varname = {...}; 的花括号平衡 JSON。"""
    m = re.search(re.escape(varname) + r"\s*=\s*", html)
    if not m:
        return None
    start = html.index("{", m.end())
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(html)):
        ch = html[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(html[start:i + 1])
    return None


def find_node(node, nid):
    if node.get("id") == nid:
        return node
    for c in node.get("children", []):
        r = find_node(c, nid)
        if r:
            return r
    return None


def is_candidate(node):
    name = node.get("name", "")
    bb = node.get("absoluteBoundingBox")
    if not bb or not name:
        return False
    if node.get("type") not in ("INSTANCE", "FRAME", "GROUP", "COMPONENT", "RECTANGLE"):
        return False
    if bb.get("width", 0) < MIN_SIZE or bb.get("height", 0) < MIN_SIZE:
        return False
    return any(k in name for k in HOTSPOT_KEYWORDS)


def _extract_text(node, limit=20):
    """收集节点后代中的 TEXT 文本。屏上文字比图层名更有辨识度，优先用作热区标签。"""
    parts = []
    total = [0]

    def walk(n):
        if total[0] >= limit:
            return
        for c in n.get("children", []):
            if c.get("visible") is False:
                continue
            if c.get("type") == "TEXT":
                t = (c.get("characters") or "").strip()
                if t:
                    parts.append(t)
                    total[0] += len(t)
            walk(c)

    walk(node)
    return " ".join(parts)[:limit]


def _gather_texts(node, out):
    """递归收集可见 TEXT 节点及屏上文字，用于判断容器是否像控件。"""
    for c in node.get("children", []):
        if c.get("visible") is False:
            continue
        if c.get("type") == "TEXT":
            t = (c.get("characters") or "").strip()
            if t:
                out.append((c, t))
        _gather_texts(c, out)


def _lift_container(text_node, parent, fw, fh):
    """从文字节点向上找最近的可点击容器。

    优先返回「只包含这一段文字」的容器（tab 单项、按钮、输入框），
    这样相邻 tab 不会被合并成一整条；找不到时退回第一个包含多段文字的
    行容器（列表行）。返回 (容器节点, 是否独占该文字)，无则 (None, False)。
    """
    tb = text_node["absoluteBoundingBox"]
    cur = parent.get(text_node["id"])
    fallback = None
    for _ in range(6):
        if not cur:
            break
        bb = cur.get("absoluteBoundingBox")
        if bb and cur.get("type") in ("FRAME", "INSTANCE", "COMPONENT", "GROUP", "RECTANGLE"):
            w, h = bb["width"], bb["height"]
            padded = w >= tb["width"] + 8 or h >= tb["height"] + 8
            if (MIN_SIZE <= w <= fw * CONTAINER_MAX_W_RATIO and MIN_SIZE <= h <= CONTAINER_MAX_H and padded):
                texts = []
                _gather_texts(cur, texts)
                total = sum(len(t) for _, t in texts)
                if len(texts) <= CONTAINER_MAX_TEXTS and total <= CONTAINER_MAX_TEXT_LEN:
                    if len(texts) == 1:
                        return (cur, True)
                    if fallback is None:
                        fallback = cur
                else:
                    break
        cur = parent.get(cur.get("id"))
    return (fallback, False)


def _promote_row(container, parent, fw):
    """把文字容器提升到列表行容器。

    列表行的特征：宽明显大于标题文字（≥1.8 倍）、高度在 40~72 之间且与文字容器接近，
    满足才提升，避免把整条 tab 栏或整个内容卡片当热区。
    """
    cb = container["absoluteBoundingBox"]
    cur = parent.get(container["id"])
    best = container
    for _ in range(4):
        if not cur:
            break
        bb = cur.get("absoluteBoundingBox")
        if bb and cur.get("type") in ("FRAME", "INSTANCE", "COMPONENT", "GROUP"):
            w, h = bb["width"], bb["height"]
            wider = w >= cb["width"] * 1.8
            taller_same_width = w >= cb["width"] * 0.85 and h >= cb["height"] + 8
            if (40 <= h <= 72 and h <= cb["height"] + 40
                    and (wider or taller_same_width)
                    and w <= fw * CONTAINER_MAX_W_RATIO):
                best = cur
        cur = parent.get(cur.get("id"))
    return best


def collect_hotspots(frame_node, limit_to_node=None):
    """收集热区候选。

    以屏上文字为锚点向上取真实容器边界（tab/按钮/输入框/列表行），
    命名命中关键词的容器作为补充；装饰性小图标默认丢弃。坐标均为帧内局部坐标。

    Args:
        frame_node: 整个 Frame 节点（计算坐标系用）
        limit_to_node: 可选，只扫描这个子节点内部（弹窗帧用，避免混入页面底层元素）
    """
    fb = frame_node["absoluteBoundingBox"]
    fw, fh = fb["width"], fb["height"]

    # 扫描根节点：默认整 Frame；弹窗帧时只扫弹窗容器节点
    scan_root = limit_to_node if limit_to_node else frame_node

    parent = {}

    def link(n):
        for c in n.get("children", []):
            if c.get("visible") is False:
                continue
            parent[c["id"]] = n
            link(c)

    link(scan_root)

    def local(node, src, pad=0):
        bb = node["absoluteBoundingBox"]
        x = round(bb["x"] - fb["x"] - pad, 2)
        y = round(bb["y"] - fb["y"] - pad, 2)
        w = round(bb["width"] + pad * 2, 2)
        h = round(bb["height"] + pad * 2, 2)
        region = _infer_region(y, h, fh)
        color_sem = _node_color_semantic(node)
        return {
            "nodeId": node["id"],
            "name": node.get("name", ""),
            "label": _extract_text(node) or node.get("name", ""),
            "type": node.get("type"),
            "src": src,
            "x": x, "y": y, "w": w, "h": h,
            # ===== 第 1 层 & 第 3 层：空间/颜色语义 =====
            "region": region,        # topbar / content / bottom_tab / keyboard_area / ...
            "color_semantic": color_sem,  # cta / link / subtle / None
        }

    results = []

    # 1) 文字锚点：短文本 -> 最近的可点击容器
    texts = []
    _gather_texts(scan_root, texts)
    for tnode, t in texts:
        if len(t) > TEXT_ANCHOR_MAX_LEN or not re.search(r"[A-Za-z\u4e00-\u9fff]", t):
            continue
        res = _lift_container(tnode, parent, fw, fh)
        box, exclusive = res
        if box:
            sub = []
            _gather_texts(box, sub)
            if sum(len(t) for _, t in sub) > BODY_TEXT_LIMIT:
                continue  # 正文段落/长回答，本身不是可点控件
            bbx = box["absoluteBoundingBox"]
            if not exclusive and (bbx["height"] < 48 or bbx["width"] > fw * 0.55):
                box = None  # tab 组 / 工具条：不整条设热区，拆成单个文字热区
            else:
                box = _promote_row(box, parent, fw)
        if box:
            results.append(local(box, "container-of-text"))
        else:
            bb = tnode["absoluteBoundingBox"]
            if bb["width"] > fw * 0.3 and bb["height"] < 36:
                continue  # 整句欢迎语/回答文案，不是可点控件
            item = local(tnode, "bare-text", pad=4)
            item["label"] = t
            results.append(item)

    # 2) 命名命中的容器（补充文字锚点覆盖不到的结构），过滤内容卡片与装饰图标
    def walk(node):
        for c in node.get("children", []):
            if c.get("visible") is False:
                continue
            if is_candidate(c):
                bb = c["absoluteBoundingBox"]
                area_ratio = (bb["width"] * bb["height"]) / (fw * fh)
                if area_ratio <= MAX_AREA_RATIO:
                    sub = []
                    _gather_texts(c, sub)
                    total = sum(len(t) for _, t in sub)
                    name = c.get("name", "")
                    icon_ok = (not sub and any(k in name for k in INTERACTIVE_ICON_KEYWORDS)
                               and bb["width"] <= DECOR_ICON_MAX and bb["height"] <= DECOR_ICON_MAX)
                    if total <= CONTAINER_MAX_TEXT_LEN and (sub or icon_ok):
                        results.append(local(c, "named-container"))
                        continue
            walk(c)

    walk(scan_root)

    # 去重：同节点、同矩形，以及被更大热区完全包含的候选都只保留最外层容器
    def contains(a, b, tol=2):
        return (a["x"] <= b["x"] + tol and a["y"] <= b["y"] + tol
                and a["x"] + a["w"] >= b["x"] + b["w"] - tol
                and a["y"] + a["h"] >= b["y"] + b["h"] - tol)

    deduped = []
    priority = {"container-of-text": 0, "bare-text": 1, "named-container": 2}
    for r in sorted(results, key=lambda r: (priority.get(r["src"], 3), -r["w"] * r["h"])):
        if any(r["nodeId"] == q["nodeId"] for q in deduped):
            continue
        # 精细热区优先：大容器只要和已选热区有包含关系就丢弃，避免整条 tab/整行吞掉单项
        if any(contains(q, r) or contains(r, q) for q in deduped):
            continue
        deduped.append(r)
    deduped.sort(key=lambda r: (r["y"], r["x"]))
    return deduped


def norm_name(s):
    """归一化名称用于匹配：去掉分隔符差异。"""
    return re.sub(r"[-_\s/·]+", "", s)


def _node_color_hsl(node):
    """从节点 fills 提取第一个可见纯色 fill 的 HSL。返回 (h,s,l) 或 None。"""
    fills = node.get("fills") or []
    for f in fills:
        if f.get("visible") is False:
            continue
        col = f.get("color")
        if not col:
            continue
        r, g, b = col.get("r", 0), col.get("g", 0), col.get("b", 0)
        mx = max(r, g, b); mn = min(r, g, b)
        l = (mx + mn) / 2
        if mx == mn:
            return (0.0, 0.0, l)
        d = mx - mn
        s = d / (2 - mx - mn) if l > 0.5 else d / (mx + mn)
        if mx == r:
            h = (g - b) / d + (6 if g < b else 0)
        elif mx == g:
            h = (b - r) / d + 2
        else:
            h = (r - g) / d + 4
        return (h / 6, s, l)
    return None


def _node_color_semantic(node):
    """根据节点 fills 颜色返回语义标签: 'cta' / 'link' / 'subtle' / None。"""
    # 也检查子节点（按钮经常是 Frame + Rectangle 背景）
    def walk(n, depth=0):
        if depth > 3:
            return None
        hsl = _node_color_hsl(n)
        if hsl:
            h, s, l = hsl
            if s > 0.25 and l > 0.2:  # 有明显色彩
                if CTA_ORANGE_HUE[0] <= h <= CTA_ORANGE_HUE[1]:
                    return "cta"
                if LINK_BLUE_HUE[0] <= h <= LINK_BLUE_HUE[1]:
                    return "link"
                if h >= CTA_RED_HUE[0] or h <= 0.02:
                    return "cta"
        for c in n.get("children", []) or []:
            r = walk(c, depth + 1)
            if r:
                return r
        return None
    return walk(node)


def _infer_region(y, h, screen_h):
    """根据热区在屏上的 y 坐标判断所属语义分区。

    优先看底部/顶部（fixed region 优先级高于 content）。
    对于跨越区域边界的元素（如 Tab Bar 行高跨 676/760），
    优先按"占比大"的区域归属。
    """
    bottom = y + h
    # 底部区域优先级更高（Tab Bar / Home Indicator / 键盘都在底部）
    if bottom >= REGION_BOTTOM_TAB[0] and bottom <= screen_h + 5:
        # 元素底部落在 bottom_tab 区间内
        if y >= REGION_BOTTOM_TAB[0] - 20:
            return "bottom_tab"
        # 只占底部一小部分（比如 keyboard 的 top 部分）也归 bottom_tab
        if bottom >= REGION_HOME_INDICATOR[0]:
            return "home_indicator"
        # 跨越 keyboard 上边界的也归 bottom_tab（底部导航通常不会跨这么大）
        return "bottom_tab"
    # Top Bar
    if y < REGION_TOPBAR[1]:
        return "topbar"
    # Keyboard 区域（iPhone 键盘约 270px 高，从 y=540 开始）
    if bottom >= REGION_KEYBOARD[0] - 100:
        return "keyboard_area"
    # Home Indicator 独立判断
    if y >= REGION_HOME_INDICATOR[0]:
        return "home_indicator"
    # Content（主内容区）
    if y <= REGION_CONTENT[1] and bottom >= REGION_CONTENT[0]:
        return "content"
    return "other"


def _is_tab_bar_pattern(hotspots, screen_h):
    """检测一组热区是否组成底部 Tab Bar：同一窄行（y 接近）、5 个左右等宽。"""
    if len(hotspots) < 2:
        return False
    ys = [h["y"] for h in hotspots]
    avg_y = sum(ys) / len(ys)
    y_range = max(ys) - min(ys)
    # 底部 15% 区域
    if avg_y < screen_h * 0.70:
        return False
    # 窄行：最大 y 差 < 40px
    if y_range > 40:
        return False
    return True


def match_image(frame_name, export_files):
    """Frame 名匹配 data/exports 下的整屏截图（@1x/@2x/@3x 均可）。"""
    target = norm_name(frame_name)
    for f in export_files:
        m = re.match(r"^(.*)@\d+(?:\.\d+)?x\.png$", f)
        if not m:
            continue
        if norm_name(m.group(1)) == target:
            return f
    return None


def strip_seq_prefix(name):
    """去掉 Frame 名开头的序号（如 05.、12、）。"""
    return re.sub(r"^\d+\s*[.、.]?\s*", "", name)


def strip_state_suffix(name):
    for a, b in STATE_SUFFIX_PAIRS:
        for suf in (a, b):
            if name == suf:
                return "", suf
            for sep in ("-", "_", " "):
                tail = sep + suf
                if name.endswith(tail):
                    return name[: -len(tail)], suf
    return name, None


def infer_action(hotspot_name, frames, self_id, hotspot=None, persistent_map=None):
    """根据热区名称、空间位置、颜色语义、跨帧持久化推断动作。

    Args:
        hotspot_name: 热区屏上文字/标签
        frames: 所有 frames 列表
        self_id: 当前帧 id
        hotspot: 可选，完整热区 dict（含 region / color_semantic）
        persistent_map: 可选，跨帧持久化元素映射 {label_norm: (target_frame_id, 出现次数)}
    """
    hn = norm_name(hotspot_name)

    # ===== 返回类关键词优先级最高 =====
    if any(k in hotspot_name for k in BACK_KEYWORDS):
        return ("back", None, "high", "返回/关闭类命名")

    self_frame = next((f for f in frames if f["id"] == self_id), None)
    is_modal = (self_frame and self_frame.get("kind") == "modal")

    region = (hotspot or {}).get("region") if hotspot else None
    color_sem = (hotspot or {}).get("color_semantic") if hotspot else None

    # ===== 第 1 层：Top Bar 区域即使命名不含返回关键词也默认 back =====
    if region == "topbar" and not is_modal:
        return ("back", None, "high", "空间语义: Top Bar 区域→back")

    # ===== 第 2 层：跨帧持久化元素 =====
    # 同一 label_norm 在多帧底部 tab 区域反复出现 → 全局导航
    if persistent_map and region == "bottom_tab":
        p = persistent_map.get(hn)
        if p and p[1] >= 3:  # 至少在 3 帧出现才视为"持久化"
            return ("goto", p[0], "high", f"跨帧持久化 Tab Bar ({hotspot_name})")

    # ===== 第 1 层 + 第 3 层：组合推断 =====
    # 空间 + 颜色作为"加分/过滤"因素
    is_cta = color_sem in ("cta", "link")
    is_keyboard = region == "keyboard_area"
    is_bottom = region == "bottom_tab"

    # 键盘区域热区（Go/完成/发送）通常是提交 → 找"下一帧"（按序号+1 或找最近的结果/询问帧）
    if is_keyboard and not is_modal and is_cta:
        # 直接 goto 序号紧邻的下一帧
        self_seq = _seq_index(self_frame["name"]) if self_frame else None
        if self_seq is not None:
            next_frames = [fr for fr in frames
                          if _seq_index(fr["name"]) == self_seq + 1
                          and fr["id"] != self_id]
            if next_frames:
                return ("goto", next_frames[0]["id"], "high", "空间+颜色: 键盘区CTA→下一帧")

    # 弹窗帧内部热区 → 默认 back（选完关闭），颜色语义只用于弹窗内部
    if is_modal:
        # 弹窗里"保存/确认"类可以特判，但默认全 back
        return ("back", None, "high", "弹窗帧默认选完关闭")

    best = None
    for fr in frames:
        if fr["id"] == self_id:
            continue
        fn = norm_name(fr["name"])
        # 共享关键词（>=2 个连续字符）
        shared = 0
        hit_word = ""
        for kw in HOTSPOT_KEYWORDS:
            kwn = norm_name(kw)
            if len(kwn) >= 2 and kwn in hn and kwn in fn:
                shared += 1
                hit_word = kw
        score = shared * 10 + len(hit_word) if shared else 0
        # 关键词没命中时，用短标签本身（tab/按钮文字）和同义词兜底。
        # 失败/重试/加载类 Frame 不作为跳转目标，避免点 tab 落到错误态；同分时看序号距离
        if not score:
            if any(k in fr["name"] for k in FAIL_HINTS):
                continue
            for lab in [hn] + [norm_name(a) for a in ALIASES.get(hotspot_name, [])]:
                if 2 <= len(lab) <= 8 and lab in fn:
                    score = 1
                    hit_word = hotspot_name
                    break
        if not score:
            continue
        # 同分时优先序号更近的 Frame（如从 03 点「重点」应去 06 而不是 08）
        fseq = _seq_index(fr["name"])
        self_seq = _seq_index(self_frame["name"]) if self_frame else None
        dist = abs(fseq - self_seq) if (fseq is not None and self_seq is not None) else 99
        key = (score, -dist)
        if best is None or key > best[0]:
            best = (key, fr, hit_word)
    if not best:
        # ===== 弹窗帧兜底 =====
        # 弹窗内部选完即关闭（语言选项/格式选项/保存选项等）
        if is_modal:
            return ("back", None, "high", "弹窗帧默认选完关闭")
        return (None, None, "none", "未找到名称关联的 Frame")

    _, target, hit_word = best
    # ===== 弹窗帧：内部热区（选完即关闭）=====
    # 弹窗帧里的热区，只有显式匹配到另一个弹窗帧时才允许跳转（swap/goto），
    # 其他情况一律 back（选完关闭弹窗）。防止短标签/关键词误匹配到非弹窗帧
    if is_modal and target.get("kind") != "modal":
        return ("back", None, "medium", f"弹窗内选完关闭(匹配到非弹窗{target['name']})")
    if is_modal and target.get("kind") == "modal":
        # 弹窗→弹窗跳转：默认降级为 back（弹窗之间通常不互跳）
        # 只有命名前缀完全相同（如 07.保存格式 ↔ 071.存个人知识库 都是"保存"类）才允许
        self_seq = _seq_index(self_frame["name"]) if self_frame else None
        tgt_seq = _seq_index(target["name"])
        self_base = strip_seq_prefix(self_frame["name"]) if self_frame else ""
        tgt_base = strip_seq_prefix(target["name"])
        same_base_name = norm_name(self_base) == norm_name(tgt_base) and len(self_base) > 0
        if not same_base_name:
            return ("back", None, "medium", f"弹窗帧非同类→back")
        pass
    # 判断是否为状态切换：去掉序号前缀和状态后缀后前缀一致
    s_base, s_suf = strip_state_suffix(strip_seq_prefix(self_frame["name"])) if self_frame else ("", None)
    t_base, t_suf = strip_state_suffix(strip_seq_prefix(target["name"]))
    if s_suf and t_suf and norm_name(s_base) == norm_name(t_base):
        return ("swap", target["id"], "high", f"状态对切换({hit_word})")
    short_label = len(hn) <= 5
    if short_label:
        # 短标签：只有目标帧与当前帧命名前缀相同（如"翻译详情页"↔"原文详情页"）
        # 或序号紧邻且命名相似才视为同级 swap；否则是跨 tab/区域的全局导航，用 goto 压栈
        same_base = norm_name(s_base) == norm_name(t_base) and len(s_base) > 0
        self_seq = _seq_index(self_frame["name"]) if self_frame else None
        tgt_seq = _seq_index(target["name"])
        # 序号紧邻（≤2）还不够，还要命名有共享关键词（排除"首页→AI翻译"这种跨 tab）
        adjacent = False
        if self_seq is not None and tgt_seq is not None and abs(tgt_seq - self_seq) <= 2:
            shared_word = any(len(kw) >= 2 and kw in self_frame["name"] and kw in target["name"]
                              for kw in HOTSPOT_KEYWORDS)
            adjacent = shared_word or norm_name(s_base) == norm_name(t_base)
        if same_base or adjacent:
            return ("swap", target["id"], "medium", f"短标签匹配({hit_word})")
        else:
            return ("goto", target["id"], "medium", f"短标签全局导航({hit_word})")
    return ("goto", target["id"], "low", f"关键词匹配({hit_word})")


def _seq_index(name):
    """取 Frame 名开头的序号，用于同分时判断距离。"""
    m = re.match(r"^(\d+)", name.strip())
    return int(m.group(1)) if m else None


def _inject_back_buttons(interactions, frames):
    """为没有返回热区的页面兜底注入 back 交互。

    两层策略：
    1. 从 frames.json 原始候选热区里找含 "关闭"/"返回" 关键词的，强制设为 back
    2. 如果原始候选里也没有（Figma 没识别成交互节点），
       在 top-left 区域创建一个默认的返回热区（iOS top bar 位置）
    """
    existing_back = {(it["frame"], tuple(it["rect"])): it["action"] == "back"
                     for it in interactions}
    existing_labels = {(it["frame"], it.get("label", "")): it["action"]
                       for it in interactions}

    injected = 0
    for fr in frames:
        fid = fr["id"]

        # 首页作为"根"不强制返回按钮
        if fid == frames[0]["id"]:
            continue

        # 已有 back？跳过（modal 帧 infer_action 默认全 back，有就跳过）
        if any(it["frame"] == fid and it["action"] == "back" for it in interactions):
            continue

        # modal 帧如果 0 个交互（Figma 没识别出任何弹窗内热区），
        # 兜底注入一个左上角默认返回热区 —— 让弹窗至少有能点的东西
        is_modal = fr.get("kind") == "modal"

        # 策略 A：从原始候选里找含返回关键词但没被识别为 back 的热区
        candidate = None
        for hs in fr.get("hotspots", []):
            label = hs.get("label", "")
            if any(k in label for k in ("关闭", "返回", "arrow-left", "back", "Back")):
                # 检查是否已存在但 action 不对（如被短标签 swap 了）
                exist_key = (fid, label)
                if exist_key in existing_labels:
                    # 强制修正为 back
                    for it in interactions:
                        if it["frame"] == fid and it.get("label") == label:
                            it["action"] = "back"
                            if "target" in it:
                                del it["target"]
                    injected += 1
                    break
                candidate = hs
                break

        if candidate:
            interactions.append({
                "frame": fid,
                "nodeId": candidate.get("nodeId", ""),
                "rect": [candidate["x"], candidate["y"], candidate["w"], candidate["h"]],
                "label": candidate.get("label", ""),
                "action": "back",
                "_reason": "注入返回按钮",
            })
            injected += 1
            continue

        # 策略 B：Figma 里没有任何返回候选 → 创建默认热区
        fw = fr.get("w", 375)
        if is_modal and fr.get("crop"):
            # modal 帧：坐标必须是 crop 局部坐标
            # 弹窗关闭按钮通常在右上角（iOS bottom-sheet / center modal 都是 32-38px 图标位）
            cw, ch = fr["crop"]["w"], fr["crop"]["h"]
            default_rect = [cw - 42, 14, 28, 28]  # 右上 28×28 关闭位（crop 局部坐标）
        else:
            # 普通 page 帧：左上角 top bar back
            default_rect = [10, 55, 64, 44]
        interactions.append({
            "frame": fid,
            "nodeId": "",
            "rect": default_rect,
            "label": "返回",
            "action": "back",
            "_reason": "兜底注入(无返回候选)",
        })
        injected += 1

    if injected:
        print(f"提示: 为 {injected} 个页面兜底注入了返回热区", file=sys.stderr)


def _chain_consecutive_frames(interactions, frames):
    """给没有 goto/swap 出口的帧补一条"逻辑下一帧"出口。

    场景：Figma 帧序号本身就是流程顺序（09→10→11→12），
    但用户没在帧内画"下一步"按钮，parse 也无法靠命名匹配推断目标。
    这时自动串起序号连续的主链，让纯编号顺序的高保真稿也能跑通。
    """
    import re as _re

    # 解析帧序号前缀
    def _parse_num(name):
        m = _re.match(r"^\s*(\d+)", name)
        return int(m.group(1)) if m else None

    by_num = {}
    for f in frames:
        n = _parse_num(f["name"])
        if n is not None:
            # 同序号多版本（如 05/051/052）保留主版本
            by_num.setdefault(n, f)

    added = 0
    for f in frames:
        # modal 帧通常在流程中作为弹窗覆盖，不参与顺序兜底
        if f.get("kind") == "modal":
            continue
        fid = f["id"]

        # 已有 goto/swap 出口 → 跳过
        has_exit = any(it["frame"] == fid and it["action"] in ("goto", "swap") and it.get("target")
                       for it in interactions)
        if has_exit:
            continue

        # 找逻辑下一帧（当前序号 +1）
        cur_num = _parse_num(f["name"])
        if cur_num is None:
            continue
        next_frame = by_num.get(cur_num + 1)
        if not next_frame or next_frame["id"] == fid:
            continue

        # 找帧里第一个非返回热区（作为补出口的载体）
        candidates = [it for it in interactions
                      if it["frame"] == fid and it.get("action") != "back"
                      and it.get("label", "").strip()
                      and not any(kw in it.get("label", "") for kw in ("关闭", "返回", "close", "Close"))]
        if candidates:
            # 把这个热区改成 goto next_frame（force 语义）
            it = candidates[0]
            it["action"] = "goto"
            it["target"] = next_frame["id"]
            it["confidence"] = it.get("confidence", "") or "chain"
            it["_reason"] = "顺序帧兜底(帧序号+1)"
            added += 1
        else:
            # 全是 back → 创建一个默认兜底出口（帧底部，模拟"下一步"位置）
            fw, fh = f.get("w", 375), f.get("h", 812)
            default_y = fh - 80 if fh > 500 else fh // 2
            interactions.append({
                "frame": fid,
                "nodeId": "",
                "rect": [fw // 2 - 60, default_y, 120, 44],
                "label": "下一步",
                "action": "goto",
                "target": next_frame["id"],
                "confidence": "chain",
                "_reason": "顺序帧兜底(无合适热区，默认创建)",
            })
            added += 1

    if added:
        print(f"提示: 为 {added} 个无出口帧兜底连上了顺序下一帧", file=sys.stderr)


def load_rules(out_dir):
    """读取 preview/rules.json（页面之间没有命名关联时的显式跳转规则）。"""
    path = os.path.join(out_dir, "rules.json")
    if not os.path.isfile(path):
        return {}
    try:
        doc = json.load(open(path, encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        print(f"警告: {path} 解析失败({e})，按无规则处理", file=sys.stderr)
        return {}
    return doc if isinstance(doc, dict) else {}


def ensure_rules_template(out_dir):
    """首次运行时写一份 rules.json 模板，字段含义自带说明。"""
    path = os.path.join(out_dir, "rules.json")
    if os.path.isfile(path):
        return
    template = {
        "_doc": {
            "用途": "自动推断不出目标时（页面间命名毫无关联）在这里显式声明跳转；匹配到的规则优先填充空动作",
            "frame": "来源 Frame：id / 名称子串 / *（任意帧）",
            "label": "热区屏上文字子串 / *（任意热区）",
            "target": "目标 Frame：id / 名称子串 / 序号(如 04) / next(下一帧) / prev(上一帧) / home(首页)",
            "force": "true 时即使自动推断已有动作也强制覆盖",
            "fallback": "兜底规则：仍没匹配到目标的热区统一用它；target 同样支持 next/prev/home/具体 Frame",
        },
        "_example": {
            "rules": [{"frame": "01.", "label": "售前", "action": "goto", "target": "04"}],
            "fallback": {"action": "goto", "target": "next"},
        },
        "rules": [],
        "fallback": None,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(template, f, ensure_ascii=False, indent=2)


def resolve_target(ref, frames, self_id):
    """把 target 简写解析成 Frame id：支持 id、名称、序号、next/prev/home。"""
    if not ref:
        return None
    ref = str(ref).strip()
    order = {f["id"]: i for i, f in enumerate(frames)}
    if ref in order:
        return ref
    low = ref.lower()
    if low in ("next", "prev", "home") and self_id in order:
        if low == "home":
            return frames[0]["id"]
        i = order[self_id] + (1 if low == "next" else -1)
        return frames[i % len(frames)]["id"]
    m = re.fullmatch(r"0*(\d+)", ref)
    if m:
        seq = int(m.group(1))
        cand = [f for f in frames if _seq_index(f["name"]) == seq]
        if cand:
            return cand[0]["id"]
    nr = norm_name(ref)
    if not nr:
        return None
    exact = [f for f in frames if norm_name(f["name"]) == nr]
    if exact:
        return exact[0]["id"]
    sub = [f for f in frames if nr in norm_name(f["name"])]
    return sub[0]["id"] if sub else None


def _rule_matches(rule, frame, label):
    """规则匹配：frame 支持 id/名称子串/*，label 支持子串/*。"""
    fr_ref = str(rule.get("frame") or "*")
    if fr_ref != "*" and fr_ref != frame["id"] and fr_ref not in frame["name"]:
        return False
    lb_ref = str(rule.get("label") or "*")
    return lb_ref == "*" or lb_ref in label


def apply_rules(interactions, frames, rules):
    """把 rules.json 的规则填进未匹配的热区，返回命中条数。

    普通规则只填补空动作，force=true 时强制覆盖；fallback 只兜底仍无动作的条目。
    """
    if not rules or not frames:
        return 0
    by_id = {f["id"]: f for f in frames}
    rule_list = [r for r in (rules.get("rules") or []) if isinstance(r, dict)]
    fallback = rules.get("fallback") if isinstance(rules.get("fallback"), dict) else None
    applied = 0
    for it in interactions:
        frame = by_id.get(it.get("frame"))
        if not frame:
            continue
        matched, is_fallback = None, False
        for rule in rule_list:
            if it.get("action") and not rule.get("force"):
                continue
            if _rule_matches(rule, frame, it.get("label") or it.get("_label") or ""):
                matched = rule
                break
        if matched is None and not it.get("action") and fallback:
            # 纯文字候选（标题、正文）不做兜底热区，避免点标题也能跳页造成误解
            if it.get("src") == "bare-text":
                continue
            matched, is_fallback = fallback, True
        if matched is None:
            continue
        action = matched.get("action") or "goto"
        if action not in ("goto", "swap", "back"):
            continue
        target = None
        if action in ("goto", "swap"):
            target = resolve_target(matched.get("target"), frames, it["frame"])
            # 目标缺失或指向自身时跳过：自跳转/自替换没有意义
            if not target or target == it["frame"]:
                continue
        it["action"] = action
        it["target"] = target
        it["confidence"] = "rule"
        it["_reason"] = "兜底规则" if is_fallback else "rules.json 规则命中"
        applied += 1
    return applied


def main():
    root = os.path.abspath(sys.argv[1])
    index_path = os.path.join(root, "index.html")
    if not os.path.isfile(index_path):
        sys.exit(f"未找到 {index_path}")

    html = open(index_path, encoding="utf-8").read()
    paged = extract_var(html, "PAGED_FRAMES")
    file_data = extract_var(html, "FILE_DATA")
    if not paged or not file_data:
        sys.exit("index.html 中未找到 PAGED_FRAMES 或 FILE_DATA，不是 Heron Handoff 导出包？")

    export_dir = os.path.join(root, "data", "exports")
    export_files = os.listdir(export_dir) if os.path.isdir(export_dir) else []
    data_dir = os.path.join(root, "data")

    doc = file_data["document"]
    raw = []
    for page in paged.values():
        for fr in page["frames"]:
            node = find_node(doc, fr["id"])
            if not node or not node.get("absoluteBoundingBox"):
                print(f"警告: 节点树中未找到 Frame {fr['id']} {fr['name']}", file=sys.stderr)
                continue
            img = match_image(fr["name"], export_files)
            rel = "../data/exports/" + img if img else None
            if not img:
                # 兜底: data/{nodeId}.png 是帧级切图(把 : 换成 -)
                fallback = fr["id"].replace(":", "-") + ".png"
                if os.path.isfile(os.path.join(data_dir, fallback)):
                    rel = "../data/" + fallback
                    print(f"提示: {fr['name']} 使用 data/{fallback} 兜底", file=sys.stderr)
                else:
                    print(f"警告: 未找到 {fr['name']} 的整屏截图", file=sys.stderr)
            bb = node["absoluteBoundingBox"]
            raw.append({
                "id": fr["id"],
                "name": fr["name"],
                "w": round(bb["width"]),
                "h": round(bb["height"]),
                "image": rel,
                "hotspots": collect_hotspots(node),
                "_node": node,
            })

    screen_h = infer_screen_height(raw) if raw else 0
    frames = []
    for fr in raw:
        node = fr["_node"]
        top_h, bottom_h = detect_fixed_regions(node, screen_h)
        fr["fixedTop"] = round(top_h)
        fr["fixedBottom"] = round(bottom_h)
        # 弹窗自动检测
        modal_info = detect_modal_frame(node, screen_h)
        if modal_info:
            fr["kind"] = modal_info["kind"]
            fr["modalType"] = modal_info["modalType"]
            fr["crop"] = modal_info["crop"]
            fr["_modalNodeId"] = modal_info["nodeId"]
            fr["_hasOverlay"] = modal_info["_hasOverlay"]
            # 弹窗帧：重新只扫描 Container 节点内部的热区
            # 这样天然就是 crop 局部坐标（Container 相对自身的坐标 ≈ 弹窗卡片内部坐标）
            container_node = None
            def find(n, nid):
                if n.get("id") == nid: return n
                for c in n.get("children", []):
                    r = find(c, nid)
                    if r: return r
                return None
            container_node = find(node, modal_info["nodeId"])
            if container_node:
                fr["hotspots"] = collect_hotspots(node, limit_to_node=container_node)
                # collect_hotspots 返回的是相对 frame_node 的坐标，
                # 弹窗帧需要相对 Container（crop 起点）的局部坐标
                # 因为 limit_to_node 内部节点的 bb 还是相对根 Frame 的绝对坐标
                cx, cy = modal_info["crop"]["x"], modal_info["crop"]["y"]
                for hs in fr["hotspots"]:
                    hs["x"] = round(hs["x"] - cx, 2)
                    hs["y"] = round(hs["y"] - cy, 2)
            print(f"提示: 检测到弹窗帧 {fr['name']} → {modal_info['modalType']} "
                  f"(crop={modal_info['crop']['w']}x{modal_info['crop']['h']} @ "
                  f"({modal_info['crop']['x']},{modal_info['crop']['y']})"
                  f"{', 有遮罩' if modal_info['_hasOverlay'] else ''})")
        fr.pop("_node", None)
        frames.append(fr)

    interactions = []

    # ===== 第 2 层：跨帧持久化元素统计 =====
    # 底部 Tab Bar 的标签在多帧重复出现 → 它们是全局导航入口
    # 收集所有帧里 region==bottom_tab 的热区 label_norm 频率
    def build_persistent_map(fs):
        # {label_norm: [(frame_id, region_is_tab), ...]}
        label_hits = {}
        for fr in fs:
            for hs in fr["hotspots"]:
                if hs.get("region") == "bottom_tab":
                    ln = norm_name(hs.get("label") or hs.get("name") or "")
                    if len(ln) < 2 or ln in ("关闭", "返回", "arrowleft"):
                        continue
                    label_hits.setdefault(ln, []).append(fr["id"])
        # 找每个高频 label 在首页/主要帧出现时的 Tab 结构
        # 简化: 统计 label 的出现次数, 然后根据帧间关系推断目标
        result = {}
        for ln, fids in label_hits.items():
            if len(fids) >= 3:  # 至少 3 帧出现才视为持久化
                # 找包含此 label 的帧名关键词最匹配的"主功能页"
                # 策略: 看第一个帧的帧名序号对应的功能页（如 AI短视频→02，知识卡片→07）
                # 简化: 用帧名里出现了此 label 相关关键词的帧
                target_frame = None
                for fr in fs:
                    if fr["id"] in fids:
                        # 找帧名里含 label 片段的（如 label="AI短视频" + 帧名="02.激活知造能力" 里没短视频 → 不匹配）
                        # 改用更宽松：找帧序号最靠前的 page 帧（非 modal）
                        if fr.get("kind") != "modal":
                            if target_frame is None or _seq_index(fr["name"]) < _seq_index(target_frame["name"]):
                                target_frame = fr
                if target_frame:
                    result[ln] = (target_frame["id"], len(fids))
        return result

    persistent_map = build_persistent_map(frames)

    for fr in frames:
        for hs in fr["hotspots"]:
            label = hs.get("label") or hs["name"]
            # 传完整 hotspot dict，让 infer_action 能用 region/color_semantic
            action, target, conf, reason = infer_action(
                label, frames, fr["id"], hotspot=hs, persistent_map=persistent_map
            )
            interactions.append({
                "frame": fr["id"],
                "nodeId": hs["nodeId"],
                "rect": [hs["x"], hs["y"], hs["w"], hs["h"]],
                "label": label,
                "action": action,
                "target": target,
                "confidence": conf,
                "_reason": reason,
                "src": hs.get("src"),
            })

    out_dir = os.path.join(root, "preview")
    os.makedirs(out_dir, exist_ok=True)
    rules = load_rules(out_dir)
    auto_mapped = sum(1 for it in interactions if it.get("action"))
    # --fallback=next|prev|home|<frame> 是走查用的兜底；完全无关联时不伪造热区，
    # 交给预览页在画板左右显示上一页/下一页按钮（build_preview.py 按帧判断）
    fb_arg = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--fallback=")), None)
    if fb_arg:
        rules["fallback"] = {"action": "goto", "target": fb_arg} if auto_mapped else None
    n_rule = apply_rules(interactions, frames, rules)

    # ===== 返回按钮兜底 =====
    # 每个非 home 的 page 帧必须至少有一个 back action 的热区。
    _inject_back_buttons(interactions, frames)

    # ===== 顺序帧兜底 =====
    # 如果一帧没有任何 goto/swap 出口，且按帧序号存在"逻辑下一帧"，
    # 自动给帧里第一个非返回热区补一条 goto next_frame，
    # 这样像 10→11→12→13 这种纯编号连续的流程不用 rules.json 也能串起来。
    _chain_consecutive_frames(interactions, frames)

    # 草稿默认只写有动作的热区，避免几十上百条未映射候选淹没需要人工确认的条目
    draft = interactions if "--keep-unmapped" in sys.argv else [it for it in interactions if it["action"]]

    with open(os.path.join(out_dir, "frames.json"), "w", encoding="utf-8") as f:
        json.dump({"frames": frames}, f, ensure_ascii=False, indent=2)

    # 已存在的 interactions.json 保留人工修改，只追加新推断出的热区
    inter_path = os.path.join(out_dir, "interactions.json")
    existing = None
    if os.path.isfile(inter_path):
        try:
            existing = json.load(open(inter_path, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            existing = None
    if existing:
        kept = {(it.get("frame"), it.get("nodeId")): it for it in existing.get("interactions", [])}
        merged = [kept.get((it["frame"], it["nodeId"]), it) for it in draft]
        merged += [it for key, it in kept.items() if key not in
                   {(i["frame"], i["nodeId"]) for i in draft}]
        interactions = merged
        doc_meta = {
            "_doc": existing.get("_doc", {}),
            "layout": existing.get("layout") or {"screenHeight": screen_h, "frames": {}},
            "home": existing.get("home") or (frames[0]["id"] if frames else None),
            "interactions": interactions,
        }
        print("检测到已有 interactions.json，保留人工修改后合并\n")
    else:
        interactions = draft
        doc_meta = {
            "_doc": {
                "action": "goto=跳转并压栈; swap=同级替换不压栈(状态切换); back=返回",
                "target": "目标 Frame 的 id; action 为 back 或 null 时不需要",
                "confidence": "推断置信度, 仅供人工核对, 不影响运行; rule=来自 rules.json 的显式规则",
                "layout": "screenHeight=单屏高度(自动推断, 可改); frames 下可按 frame id 覆盖 fixedTop/fixedBottom",
                "rules": "页面之间没有命名关联时, 在 preview/rules.json 里写 frame/label/target 规则, 可指定 next/prev/home",
            },
            "layout": {
                "screenHeight": screen_h,
                "frames": {},
            },
            "home": frames[0]["id"] if frames else None,
            "interactions": interactions,
        }
    # 合并后再过一遍规则：把旧草稿里动作仍为 null 的条目也补上（幂等，已填动作的条目不受影响）
    n_rule += apply_rules(interactions, frames, rules)
    ensure_rules_template(out_dir)
    with open(inter_path, "w", encoding="utf-8") as f:
        json.dump(doc_meta, f, ensure_ascii=False, indent=2)

    # 打印核对表
    id2name = {f["id"]: f["name"] for f in frames}
    print(f"解析完成: {len(frames)} 个 Frame, 单屏高度 {screen_h}, 热区候选 {sum(len(f['hotspots']) for f in frames)} 个\n")
    scrollable = [f for f in frames if f["h"] > screen_h + 4]
    if scrollable:
        print("可滚动画板（固定区已推断，可在 interactions.json 的 layout.frames 覆盖）:")
        for f in scrollable:
            print(f"  {f['name'][:30]:32} 高度 {f['h']}  固定顶 {f['fixedTop']} / 固定底 {f['fixedBottom']}")
        print()
    print(f"{'Frame':<28} {'热区':<22} {'动作':<6} {'目标':<28} 置信度")
    for it in interactions:
        fr_name = id2name.get(it["frame"], "?")[:26]
        tgt = id2name.get(it.get("target", ""), "-")[:26] if it.get("target") else "-"
        act = it["action"] or "(待指定)"
        print(f"{fr_name:<28} {it['label'][:20]:<22} {act:<6} {tgt:<28} {it.get('confidence', '')}")
    all_unmapped = sum(1 for i in interactions if i.get("confidence") == "none")
    missing = sum(1 for i in interactions if not i["action"])
    total_hs = sum(len(f["hotspots"]) for f in frames)
    print(f"\n待人工核对: {missing} 条未指定动作；草稿已写入 {len(draft)} 条有动作的热区。"
          f"\n其余 {total_hs - len(draft)} 个候选坐标见 frames.json，需要时再手动补进 interactions.json（加 --keep-unmapped 可全量写入）。")
    if n_rule:
        print(f"rules.json 规则补全了 {n_rule} 条（置信度 rule，核对表里逐条列出）。")
    auto_mapped = sum(1 for it in interactions if it.get("confidence") != "rule" and it.get("action"))
    if not auto_mapped and total_hs:
        print("提示: 这批页面之间没有可用的命名关联。为避免标题/正文被误当成热区，未生成兜底热区；"
              "预览页会在画板左右显示上一页/下一页按钮。")

    # ===== 自动输出功能流程描述 =====
    describe_flow(frames, interactions, out_dir, home_fid=frames[0]["id"] if frames else None)


def describe_flow(frames, interactions, out_dir, home_fid):
    """在 interactions.json 写完后，生成一份人可读的功能流程描述。
    目的：让用户 parse 完马上就能看到主流程是什么、有没有断点、哪些页是弹窗。
    输出：preview/flow.md（结构化流程描述）+ 终端摘要。
    """
    if not frames:
        return
    id2name = {f["id"]: f["name"] for f in frames}
    name2id = {f["name"]: f["id"] for f in frames}
    modal_ids = {f["id"] for f in frames if f.get("kind") == "modal"}

    # 构建帧间图（过滤自指 + 弹窗→弹窗 + 底部 tab 指向自己）
    tab_labels = {"知识卡片", "AI短视频", "AI翻译", "AI播客", "学习路径", "首页", "提炼干货", "业务锦囊"}
    graph_out = {f["id"]: [] for f in frames}
    graph_in = {f["id"]: [] for f in frames}

    for it in interactions:
        if it["action"] in ("goto", "swap") and it.get("target"):
            src, dst = it["frame"], it["target"]
            if src == dst:
                continue  # 自指跳转跳过
            # 底部 tab 指向自己也跳过
            if it["label"].strip() in tab_labels and it.get("region") == "bottom_tab":
                continue
            graph_out[src].append((dst, it["label"], it["action"]))
            graph_in[dst].append((src, it["label"], it["action"]))

    # 弹窗的"打开关系"单独收集（谁 goto 到弹窗）
    modal_openers = {}  # modal_id → [(opener_id, label)]
    for mid in modal_ids:
        modal_openers[mid] = [(sid, lbl) for sid, lbl, _ in graph_in.get(mid, [])]

    # 断点检测：弹窗帧不参与（弹窗的出口=back 回到 opener）
    page_frames = [f for f in frames if f.get("kind") != "modal"]
    no_exit = [f for f in page_frames if not graph_out[f["id"]] and f["id"] != home_fid]
    no_entry = [f for f in page_frames if not graph_in[f["id"]] and f["id"] != home_fid]
    # 弹窗无入口单独检测（真没人打开的弹窗才报告）
    orphan_modals = [f for f in frames if f.get("kind") == "modal" and not modal_openers.get(f["id"])]

    # 找主链路：从 home 出发 DFS 最长路径（跳过 modal 帧作为链中间节点）
    def dfs(node, visited, path):
        visited.add(node)
        path.append(node)
        best = path[:]
        for dst, _, _ in graph_out.get(node, []):
            if dst not in visited and dst not in modal_ids:
                cand = dfs(dst, visited, path)
                if len(cand) > len(best):
                    best = cand
        path.pop()
        visited.discard(node)
        return best

    main_chain = dfs(home_fid, set(), []) if home_fid else []

    # 写 flow.md
    md = []
    md.append("# 功能流程描述")
    md.append("")
    page_cnt = sum(1 for f in frames if f.get("kind") != "modal")
    modal_cnt = len(modal_ids)
    md.append(f"> 自动生成 · 共 **{len(frames)} 帧**（**{page_cnt} 页面** + **{modal_cnt} 弹窗**）")
    md.append("")

    # === 主流程 ===
    md.append("## 🎯 主流程")
    md.append("")
    if main_chain:
        for i, fid in enumerate(main_chain):
            f = next(x for x in frames if x["id"] == fid)
            prev = main_chain[i-1] if i > 0 else None
            step_label = ""
            modal_callout = ""

            if prev:
                # 看 prev → 当前帧 之间有没有弹窗
                exits = graph_out.get(prev, [])
                for dst, lbl, act in exits:
                    if dst == fid:
                        step_label = lbl[:20]
                        break
                    if dst in modal_ids:
                        # prev 打开了一个弹窗（弹窗通常在主步骤之前出现）
                        mf = next((x for x in frames if x["id"] == dst), None)
                        if mf and dst not in main_chain:
                            modal_callout = f"\n  ```📦 {mf['name']} ({mf.get('modalType','')}) ← 点 `{lbl[:20]}`\n     弹窗内选完即关闭（back 回到 {id2name[prev][:16]}）\n  ```"
                        break

            md.append(f"{i+1}. **{f['name']}**" + (f"\n   ← 点 `{step_label}`" if step_label else ""))
            if modal_callout:
                md.append(modal_callout.strip())
            # 当前帧自己有没有打开弹窗
            opens_modal = [(dst, lbl) for dst, lbl, _ in graph_out.get(fid, []) if dst in modal_ids]
            if opens_modal and fid in main_chain:
                for dst, lbl in opens_modal:
                    mf = next((x for x in frames if x["id"] == dst), None)
                    if mf:
                        md.append(f"   📦 可打开 **{mf['name']}**（`{mf.get('modalType','')}`）← 点 `{lbl[:20]}` · 选完 back")
        md.append("")
    else:
        md.append("_未找到从首页出发的链路（页面之间没有命名关联）_")
        md.append("")

    # === 弹窗地图 ===
    if modal_ids:
        md.append("## 📦 弹窗清单")
        md.append("")
        md.append("弹窗不会直接跳转，内部热区默认 `back`（选完即关闭回到打开它的页面）。")
        md.append("")
        for mid in sorted(modal_ids):
            mf = next(x for x in frames if x["id"] == mid)
            openers = modal_openers.get(mid, [])
            md.append(f"### {mf['name']} — `{mf.get('modalType','')}`")
            if openers:
                md.append("**从哪里打开：**")
                for sid, lbl in openers:
                    md.append(f"- 从 `{id2name[sid]}` 点 `{lbl[:20]}` → goto")
            else:
                md.append("**从哪里打开：** _(无入口 · 需要 rules.json 声明)_")
            # 弹窗内热区
            modal_hs = [it for it in interactions if it["frame"] == mid]
            if modal_hs:
                md.append("**弹窗内热区：**")
                for it in modal_hs:
                    lbl = it.get("label", "")[:20]
                    act = it.get("action", "?")
                    md.append(f"- `{lbl}` → {act}")
            md.append("")

    # === 链路断点 ===
    warnings = []
    if no_exit:
        warnings.append(("⚠️ 页面无出口（缺下一步）", [f"- **{f['name']}** — 需要一个 goto 的热区" for f in no_exit]))
    if no_entry:
        warnings.append(("⚠️ 页面无入口", [f"- **{f['name']}** — 没有任何帧通过 goto/swap 到达它" for f in no_entry]))
    if orphan_modals:
        warnings.append(("⚠️ 弹窗无入口（真没人打开）", [f"- **{f['name']}**" for f in orphan_modals]))

    if warnings:
        md.append("## 🔧 待核对")
        md.append("")
        for title, items in warnings:
            md.append(f"### {title}")
            for item in items:
                md.append(item)
            md.append("")

    # === 每帧详情（折叠式） ===
    md.append("<details><summary>📄 全部帧交互详情（可折叠）</summary>")
    md.append("")
    md.append("| # | 帧 | 入口 | 出口 |")
    md.append("|---|-----|------|------|")
    for f in frames:
        fid = f["id"]
        kind = "📦" if f.get("kind") == "modal" else "📄"
        en = graph_in.get(fid, [])
        ex = graph_out.get(fid, [])
        back_cnt = sum(1 for it in interactions if it["frame"] == fid and it["action"] == "back")
        en_str = ", ".join(f"`{lbl[:12]}`" for _, lbl, _ in en[:2]) or "—"
        ex_parts = [f"`{lbl[:12]}`→{act}" for _, lbl, act in ex[:2]]
        if back_cnt:
            ex_parts.append(f"{back_cnt}×back")
        ex_str = ", ".join(ex_parts) or "—"
        md.append(f"| {kind} | **{f['name']}** | {en_str} | {ex_str} |")
    md.append("")
    md.append("</details>")
    md.append("")

    # 写文件
    flow_path = os.path.join(out_dir, "flow.md")
    with open(flow_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    # 终端摘要
    print("\n" + "=" * 60)
    print("📋 功能流程自动描述 (preview/flow.md)")
    print("=" * 60)
    if main_chain:
        print("主链路:", " → ".join(id2name[fid][:14] for fid in main_chain))
    warn_cnt = len(no_exit) + len(no_entry) + len(orphan_modals)
    if warn_cnt:
        print(f"⚠️ 待核对 {warn_cnt} 处（页面无出口/入口 {len(no_exit)+len(no_entry)}, 无入口弹窗 {len(orphan_modals)}）")
    else:
        print("✅ 链路完整（弹窗自动视为有效终点）")
    if no_entry:
        short = [f['name'][:14] for f in no_entry if f['id'] != home_fid]
        if short:
            print(f"⚠️ 缺入口: {', '.join(short)}")
    if not no_exit and not no_entry:
        print("✅ 链路完整，每帧都有入口和出口")
    print(f"完整描述: {flow_path}")


if __name__ == "__main__":
    main()
