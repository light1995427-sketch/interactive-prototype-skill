---
name: interactive-prototype
description: Convert a Heron Handoff / Figma handoff export package into a clickable interactive preview HTML. Use when the user provides a handoff export folder and asks for 可交互预览, 点击演示, interactive prototype, or clickable demo. Do not use for design-to-code implementation.
---

# Interactive Prototype

把 Heron Handoff（figma 开发交付插件）导出的文件包转换为可点击交互的 `preview.html`。

## 核心原则

- 不重新实现设计稿。每个 Frame 用 `data/exports/` 下现成的整屏 `@2x.png` 截图做视觉，保真度 100%。
- 产物是**单个自包含 `preview.html`**：构建时截图全部 base64 内嵌，不依赖原包，拷走即可演示。
- 交互通过热区覆盖层实现，热区坐标来自 `index.html` 内嵌的 `FILE_DATA` 节点树的 `absoluteBoundingBox`，精度与图层一致。
- 组件状态切换（播放中/未播放、下载中/下载成功等）在这类导出里通常是独立 Frame，用 `swap` 动作（同级替换、不压返回栈）表达。

## 导出包结构（解析依据）

- `index.html` 单行文件，内嵌三个变量：`PAGED_FRAMES`（Frame id + 名称清单）、`SETTINGS`、`FILE_DATA`（完整 Figma 节点树 JSON）
- `data/exports/{Frame名}@Nx.png`：整屏截图，倍数可能是 @1x/@2x/@3x。文件名中 `-` 会被替换为 `_`（如 `05.xxx-未播放` → `05.xxx_未播放@2x.png`），解析器已做归一化匹配
- `data/{nodeId把:换成-}.png`：帧级/节点级切图，整屏截图缺失时用它兜底（倍数可能比 exports 低，视觉可接受）

## 画板高度与滚动

导出包里的画板不一定等于一屏手机高度（可能是长页面）。运行时按"单屏高度"裁切出视口：

- **单屏高度推断**：多个 Frame 高度不同时取众数；高度全一致且明显高于手机宽高比（宽 ≤500 且高 > 宽×2.165）时，按该比例推断单屏高度；其余情况视为无滚动
- **固定区域**：候选条需同时满足——全宽（≥90% Frame 宽）、锚定在 Frame 顶部/底部、高度不超过单屏 35%，**且自身或任一祖先命名命中页头/页脚语义**（`HEADER_HINTS`/`FOOTER_HINTS`，如"状态栏""导航""tabbar""底部"等，词表在脚本顶部）。顶部从 y≈0 起沿边界层叠展开取最大 `y+h`，底部取锚定底边块的最大 `h`。命名无语义时宁可不固定，也不错钉内容区；推断错了在 `layout.frames` 手工覆盖
- **运行时**：缺口内为可滚动内容，顶部/底部固定区从同一张截图按 `background-position` 裁切后常驻显示，滚动时不跟随；落在固定区内的热区会自动挂到固定层
- **人工覆盖**：`interactions.json` 的 `layout.screenHeight` 改单屏高度，`layout.frames[frameId]` 改某帧的 `fixedTop` / `fixedBottom`。推断错了就改这里，再跑 `build_preview.py`

## 工作流

严格按顺序执行，不要跳步。

### 1. 解析并生成交互草稿

```bash
python3 <skill_dir>/scripts/parse_handoff.py <导出包目录>
```

产物（写入 `<导出包目录>/preview/`，不污染原始文件）：

- `frames.json`：Frame 清单（id、名称、宽高、截图相对路径）+ 每个 Frame 的**全部热区候选**（节点 id、名称、Frame 内局部坐标、来源 `src`）。手工追加弹窗帧时可省略宽高与截图，改用 `kind: "modal"` + `sameImageAs`（见第 2 步）
- `interactions.json`：推断出的交互映射草稿，每条含 `confidence`（`high`/`medium`/`low`/`none`/`rule`）
- `rules.json`：显式跳转规则模板（首次运行自动生成，页面之间没有命名关联时用它兜底）

草稿默认**只写入自动推断出动作的热区**，未识别的候选留在 `frames.json` 里备查，避免上百条空动作淹没核对。需要全量清单时加 `--keep-unmapped`：

```bash
python3 <skill_dir>/scripts/parse_handoff.py <导出包目录> --keep-unmapped
```

运行后把推断结果汇总表展示给用户，**必须让用户确认或修正后再进入下一步**。低置信度和未映射的热区逐条与用户核对。

### 2. 确认 / 修正 interactions.json

动作只有三种：

- `goto`：跳转到目标 Frame 并压入返回栈（页面跳转）
- `swap`：替换当前 Frame 不压栈（组件状态切换，如未播放→播放中）
- `back`：返回上一帧（返回、关闭类按钮）

字段说明见 `interactions.json` 顶部的 `_doc`。用户用自然语言描述的跳转关系（如"首页点搜索图标进结果页"），先按名称匹配到节点和 Frame，再写入 JSON。

#### 页面之间没有命名关联时：用 `rules.json` 声明跳转

自动推断依赖"热区文字"与"目标 Frame 名称"共享关键词。当两页命名毫无关系（如首页的"售前销售服务文档"其实要进"04.外服部门售前任务文档列表"），推断必然落空。此时在 `preview/rules.json` 里写显式规则，`parse_handoff.py` 会在自动推断之后套用，把空动作补全：

```json
{
  "rules": [
    {"frame": "01.", "label": "售前销售", "action": "goto", "target": "04"},
    {"frame": "*", "label": "重新生成", "action": "goto", "target": "next"}
  ],
  "fallback": null
}
```

- `frame`：来源 Frame，支持 id、名称子串、`*`（任意帧）
- `label`：热区屏上文字子串，`*` 表示任意热区
- `target`：目标 Frame，支持 id、名称子串、序号（`"04"`）、`next`/`prev`/`home`（按 Frame 顺序，末帧 next 环回首页）
- `force: true`：即使自动推断已有动作也强制覆盖；默认只填补空动作
- `fallback`：兜底规则，仍未匹配到目标的热区统一用它

规则命中条目标记为 `confidence: rule`，并在核对表里单独列出，方便逐条确认。目标解析不到、或解析成当前帧自身的规则会被跳过。

#### 完全无关联：不造假热区，改用左右翻页

自动推断 0 条命中（整批页面命名互不相关）时，`parse_handoff.py` **不会**给标题、正文等候选伪造热区，只打印提示。预览页 `preview.html` 会自动在**当前帧没有任何有效热区时**，于画板左右显示 `‹` / `›` 上一页下一页按钮（首帧禁用左键、末帧禁用右键），方向键 ← → 同样可用。这样点哪里都不会出现"点标题也能跳页"的误解。

若只想在部分关联的包里补全少量跳转，仍可用 `--fallback=`，它只会作用于有容器包裹的候选，纯文字标题一律跳过：

```bash
python3 <skill_dir>/scripts/parse_handoff.py <导出包目录> --fallback=next   # 也可用 prev / home / 具体 Frame
```

注意：`--fallback` 仍是走查用的临时手段，正式交付建议写精确规则或手工映射。

#### 弹窗 / 浮层：用 `kind=modal` + `sameImageAs`，不要复制整条帧

同一个弹窗（如"选择模板"）常被多个页面打开，且打开后走向不同目标。此时**不要**把 `frames.json` 里那份截图和帧条目整个复制几份——改成在 `frames.json` 里追加轻量帧，只声明 id、名称与复用来源：

```json
{
  "id": "modal:select-template@push",
  "name": "选择模板弹窗（推送）",
  "kind": "modal",
  "sameImageAs": "926:65350"
}
```

`build_preview.py` 会从被引用的页面帧继承 `w/h/image/fixedTop/fixedBottom`，同一张截图只内嵌一次。效果：

- 弹窗帧**不出现在**页面列表与 `←` / `→` 顺序翻页里，只能被热区打开，标题栏显示"· 弹窗"
- 打开弹窗用 `goto`（压栈），弹窗里的"取消/关闭"用 `back`，会自动回到**打开它的那一页**，多入口也不会跳错
- 弹窗帧同样可以在 `interactions.json` 里配自己的后续目标，按来源区分

### 3. 生成预览

```bash
python3 <skill_dir>/scripts/build_preview.py <导出包目录>
```

产物：`<导出包目录>/preview/preview.html`。所有截图 base64 内嵌为 data URI（同图只存一份，帧里存下标），**单文件即可拷走演示**，不依赖原包。若有 Frame 缺截图会报错退出，需先补齐。

build 会先做两项自检，输出在 stdout / stderr：

- **截图比例校验**：逐帧读 PNG 头，比对截图宽高比与画板 `w/h`。偏差 >2% 时告警（这类错误会让整页被纵向拉伸/压扁），并自动列出 `data/{nodeId}.png` 或比例匹配的候选截图
- **跳转自检**：目标帧不存在、跳向自身、页面无入口、页面无出口，逐条告警；同时把跳转关系写成 `<导出包目录>/preview/flow.md`（Mermaid 图），可直接给用户核对流程分支是否齐全

用浏览器打开验证：

- 所有热区点击行为符合 interactions.json
- 长画板可滚动，顶部/底部固定区在滚动时保持不动；标题带"可滚动"标记
- `goto` 可返回（顶栏返回键 / ESC），`swap` 不产生返回历史
- 启用"热区"开关可看到所有可点区域轮廓；点击空白处会闪烁提示热区位置
- 方向键 ← → 顺序浏览 Frame
- 当前帧没有任何有效热区时，画板左右出现 `‹` / `›` 翻页按钮（无关联页面的默认走查方式）
- 弹窗帧：打开后标题带"· 弹窗"、不占页码；ESC / 「返回」能回到打开它的那一页；页面列表里看不到弹窗帧

验证通过后把 `preview/preview.html` 交付给用户。

## 热区候选筛选规则（parse_handoff.py 已实现，调参时改这里）

热区精度取决于"取到真实交互容器"，而不是按图层名猜节点。判定顺序如下（常量都在脚本顶部）：

**1. 文字锚点（主路径）**

- 递归收集当前 Frame 内所有可见 TEXT 节点，文字长度 ≤ 24 且含中英文时才作为锚点（更长视为正文段落）
- 从文字节点向上找最近的可点击容器，**优先返回"只包含这一段文字"的容器**：tab 单项、按钮、输入框据此得到独立小热区，相邻 tab 不会被合并成一整条
- 找不到独占容器时，退回第一个包含多段文字的容器作为 fallback（对应列表行）
- 容器约束：宽 ≤ Frame 宽 62%、高 ≤ 190、内部文本 ≤ 4 条且总长 ≤ 80 字；超出说明是内容卡片或正文，立即停止上溯
- 容器必须比文字本身至少大 8px（宽或高），否则视为纯文字节点

**2. 列表行提升**

文字容器明显小于整行时向上提升到行容器：高度落在 40~72、宽 ≥ 文字容器 1.8 倍（或同宽且高出 ≥8px），且宽 ≤ Frame 宽 62%。逐级上溯时记录**最后一个**满足条件的祖先（不是第一个），行热区才能覆盖整行可点区域，同时不会吞掉整条 tab 栏。典型结果：文件列表行 `434×58`、tab 单项 `52×36`、按钮 `110×36`。

**3. tab 组拆分**

非独占容器（fallback 行）若高度 < 48 或宽 > Frame 宽 55%，视为"整条 tab 栏/工具条"而非单行，不生成热区，改由内部文字各自命中独占容器。

**4. 正文与装饰过滤**

- 容器内文本总长 > 300 视为正文段落/长回答，丢弃
- 整句文案过滤：宽 > Frame 宽 30% 且高 < 36 的多字标题（如"第一章 金融市场体系"）丢弃
- 无文字图标只在尺寸 ≤ 64 且命名命中交互语义（返回/关闭/搜索/播放/暂停/下载/上传/设置/展开/收起/更多/back/close/search 等）时保留，其余装饰图标一律丢弃
- 命名命中关键词的容器作为补充路径：`icon`、`按钮`、`btn`、`tab`、`卡片`、`播放`、`暂停`、`下载`、`保存`、`搜索`、`返回`、`关闭`、`导航`、`设置`、`倍速`、`前进`、`后退`

**5. 去重与优先级**

同一区域多路径命中时按 `container-of-text`(0) < `bare-text`(1) < `named-container`(2) 保留优先级最高者。再做双向包含检查：一个候选完整包含另一个时保留外层，但外层面积超过 Frame 40% 时改留子节点（避免整块内容区被点走）。

**6. 可见性与尺寸**

- `visible: false` 的子树整体跳过（导出数据里大量隐藏副本/画布外备选层，不过滤会产生约六成噪音候选）
- 宽/高 ≥ 12px 且不超过 Frame 本身；只有 `FRAME`/`INSTANCE`/`COMPONENT`/`GROUP`/`RECTANGLE` 可作为容器
- 候选标签优先取后代 TEXT 的屏上文字（限 20 字），取不到才用图层名——组件名（如"08.表格--tableContainer/列"）换成实际文字后，核对表和自动推断都更准

**7. 推断配对**

- 热区标签与目标 Frame 名称共享 ≥2 字中文关键词时配对
- 两个 Frame 名前缀相同、仅状态后缀不同（未播放/播放中、下载中/下载成功等）时动作为 `swap`
- 短标签（≤5 字，多为 tab）允许经 `ALIASES` 同义词（摘要↔概览、提问↔对话）配对；打分固定为 1，`FAIL_HINTS`（失败/重试/Loading/解析中）的 Frame 不作为目标，同分时按 Frame 序号距离取最近
- 短标签命中判定为 `swap` + `medium` 置信度
