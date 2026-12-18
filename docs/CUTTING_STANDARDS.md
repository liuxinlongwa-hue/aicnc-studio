# 切削参数标准对照（材料 → 刀具 → 转速 / 切深 / 进给）

> 依据公开的刀具厂商与切削数据整理。数值是「保守起点」——实际还要按机床刚性、夹持悬伸、冷却、刀具涂层修正，本项目的 `_calc_cutting_params()` 已做这层修正。

## 主要来源

- RivCut Feeds & Speeds — 按材料的 SFM 区间与 1/4″ 刀每齿进给：https://www.rivcut.com/resources/feeds-speeds-calculator
- Maritool 4 刃 TiAlN 立铣刀 Speed & Feed 表：https://www.maritool.com/images/speeds-and-feeds-1001-1002.pdf
- NS Tool MUGEN 4 刃立铣刀 — 刃长 2D/3D 系列（D ≥ 3）：https://us.ns-tool.com/en/download/pdf/MUGEN%20COATING%20PREMIUM%20PLUS_en.pdf
- Xometry — 刃数选择（排屑 / 芯径强度 / 表面质量）：https://xometry.asia/en/types-of-cnc-milling-cutters-guide/
- NSB 钻头切削条件 — 通孔钻深超出 20–30%×D：https://data.moldino.com/catalog_pdf/nsb_series_e.pdf
- Fusion 360 底部高度（Bottom Height，孔底加 Offset；Drill Tip Through Bottom）：https://help.autodesk.com/view/fusion360/CHS/?guid=MFG-REF-BOTTOM-HEIGHT

## 材料 → 线速度 SFM / 每齿进给 / 刃数（RivCut 表，碳化钨刀 + 水冷，起点）

| 材料 | SFM | m/min | 1/4″ 刀每齿进给 | 刃数 |
|---|---|---|---|---|
| Aluminum 6061 | 800–1,000 | 244–305 | 0.003–0.005″ (0.076–0.127 mm) | 2–3 |
| Aluminum 7075 | 600–800 | 183–244 | 0.002–0.004″ (0.051–0.102) | 2–3 |
| Steel 1018 (≈Q235/A3) | 300–400 | 91–122 | 0.002–0.004″ | 4 |
| Steel 4140 (≈40Cr) | 200–300 | 61–91 | 0.002–0.003″ | 4 |
| Stainless 304 | 100–150 | 30–46 | 0.001–0.003″ | 4–5 |
| Stainless 316 | 80–120 | 24–37 | 0.001–0.002″ | 4–5 |
| Titanium Ti-6Al-4V | 60–100 | 18–30 | 0.001–0.002″ | 4 |
| Brass 360 | 400–600 | 122–183 | 0.003–0.005″ | 2–4 |
| Delrin / POM | 500–800 | 152–244 | 0.004–0.008″ | 2 |
| PEEK | 200–400 | 61–122 | 0.002–0.004″ | 2–3 |

## 几何/刀具侧的通用结论

- 刃长（Length of Cut）：标准立铣刀常见 2D（短）和 3D（长）系列（NS Tool）。刃长不是「想切多深就多深」，实际切深上限 = 刃长 × 0.60–0.65（按刚性/涂层）。
- 柄径：多数整体立铣刀柄径 = 刃径；变细颈刀（undercut）要查 shank_diameter 是否大过槽宽。项目里 `shank_diameter` 用于 `chk_holder` 防剐蹭校验。
- R角：平底立铣刀 R=0（尖角）；开粗常用圆鼻刀 R = 0.2–0.5×D 提高刃口强度；R 越大越抗崩，但拐角清不到。项目 `corner_radius` 字段已有。
- 刃数：铝/塑料 2–3 刃（大排屑槽）；钢/不锈钢 4–5 刃（芯径厚、可承受大 fz）；钛 4 刃大螺旋角。
- 侧铣最大铣深：≤ 刃长（通常 ≤0.65×刃长）；侧铣径向切宽 ae 推荐 40–60%×D（常规开粗）/ 10–15%×D（高效摆线）。
- 通孔钻深：钻头尖端要超出板底，约 20–30%×D（另加 118° 钻尖长度 (d/2)/tan59°）。

## 本项目如何落地

- `MaterialPreset` 增加 `recommended_flutes` / `recommended_tool` / `vc_range_text` / `fz_range_text`；第 2 步材料卡直接显示「标准推荐刀具 · 刃数 · 线速区间 · 每齿进给」。
- 新增材料：316L（ss_316）、40Cr/4140（steel_40cr）、TC4（ti_tc4）、6063 铝（al_6063）、PEEK（peek）。
- 304 的 Vc 55→45 m/min（原值 180 SFM 超出 RivCut 100–150 SFM 区间，校准回标准值）。
- 计算依旧走 `_calc_cutting_params()`：Vc→RPM（封顶机器 max_rpm）、fz→进给（RCTF 径向切薄补偿）、ap/ae 按机床刚性/悬伸/冷却/攻击性修正。
