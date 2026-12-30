"""车间生产级工艺指导书（Setup Sheet HTML，可直接浏览器打印 / 另存 PDF）。"""

from __future__ import annotations

import html
from datetime import datetime

from app.models.schemas import PartModel, PlanResponse


def _esc(v: object) -> str:
    return html.escape(str(v or ""))


def build_setup_sheet_html(part: PartModel, plan: PlanResponse) -> str:
    """生成可直接打印/另存为 PDF 的工业车间装夹与首件检验工艺单。"""
    sheet = plan.setup_sheet
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    # 生成简易 SVG 装夹与零点俯视图
    lx = max(20.0, float(part.length_x))
    ly = max(20.0, float(part.width_y))
    sx = max(lx, float(part.stock_x))
    sy = max(ly, float(part.stock_y))
    pad = 18.0
    vb_w = sx + pad * 2
    vb_h = sy + pad * 2

    from app.services.cam_engine import compute_origin_offset
    ox, oy = compute_origin_offset(part)
    ox_svg = pad + (sx - lx) / 2.0 + ox
    oy_svg = pad + (sy - ly) / 2.0 + (ly - oy)

    # 压板/虎钳 SVG 块
    fix_rects = []
    for fz in part.fixtures:
        fx = pad + (sx - lx) / 2.0 + fz.x_min
        fy = pad + (sy - ly) / 2.0 + (ly - fz.y_max)
        fw = max(4.0, fz.x_max - fz.x_min)
        fh = max(4.0, fz.y_max - fz.y_min)
        fix_rects.append(
            f'<rect x="{fx:.1f}" y="{fy:.1f}" width="{fw:.1f}" height="{fh:.1f}" '
            f'fill="rgba(239,68,68,0.22)" stroke="#dc2626" stroke-width="0.9" stroke-dasharray="3,2"/>'
        )

    part_x0 = pad + (sx - lx) / 2.0
    part_y0 = pad + (sy - ly) / 2.0
    part_shape_svg = (
        f'<circle cx="{part_x0 + lx / 2:.1f}" cy="{part_y0 + ly / 2:.1f}" r="{min(lx, ly) / 2:.1f}" '
        f'fill="#dbeafe" stroke="#1d4ed8" stroke-width="1.2"/>'
        if part.part_shape == "circular"
        else f'<rect x="{part_x0:.1f}" y="{part_y0:.1f}" width="{lx:.1f}" height="{ly:.1f}" '
        f'fill="#dbeafe" stroke="#1d4ed8" stroke-width="1.2"/>'
    )

    tool_rows = "".join(
        f"""
        <tr>
          <td class="mono bold">{_esc(t['tool_number'])}</td>
          <td>{_esc(t['tool_name'])}</td>
          <td class="mono">D{_esc(t['diameter'])}</td>
          <td class="mono">&ge; {_esc(t['min_stickout_mm'])} mm</td>
          <td class="mono">S{_esc(t['rpm'])}</td>
          <td>{_esc('、'.join(t['ops']))}</td>
        </tr>
        """
        for t in sheet.tool_sequence
    )

    op_rows = "".join(
        f"""
        <tr>
          <td class="mono">{o.order:02d}</td>
          <td>{_esc(o.feature_name)}</td>
          <td>{_esc(o.op_label)}</td>
          <td class="mono">T{o.tool_number:02d}</td>
          <td class="mono">S{o.rpm} / F{o.feed_xy}</td>
          <td class="mono">ap={o.step_down:g} / ae={o.step_over:g}</td>
          <td class="mono">{round(o.estimated_seconds / 60.0, 2):g} min</td>
        </tr>
        """
        for o in plan.operations
        if not o.skipped
    )

    qc_items = []
    qc_items.append(f"成品总厚 Z：{part.thickness_z:g} mm")
    qc_items.append(f"外形尺寸：{lx:g} × {ly:g} mm")
    for f in part.features:
        if not f.enabled:
            continue
        if f.type == "hole" and f.diameter:
            qc_items.append(
                f"{f.name}：孔径 Ø{f.diameter:g} mm，深度 {'通孔' if f.through else f'{f.depth:g} mm'}"
                + (f"（螺纹 {f.thread_spec}）" if f.thread_spec else "")
            )
        elif f.type in ("pocket", "slot") and f.width and f.length:
            qc_items.append(f"{f.name}：{f.length:g} × {f.width:g} × 深 {f.depth:g} mm")
    qc_html = "".join(f"<li>{_esc(q)}</li>" for q in qc_items[:10])
    rem_html = "".join(f"<li>{_esc(r)}</li>" for r in sheet.operator_reminders)

    total_min = round(plan.total_estimated_seconds / 60.0, 1)
    bounds = (plan.nc_summary or {}).get("bounds") or {}
    bounds_txt = (
        f"X[{bounds.get('x_min', 0)}..{bounds.get('x_max', 0)}] / "
        f"Y[{bounds.get('y_min', 0)}..{bounds.get('y_max', 0)}] / "
        f"Z[{bounds.get('z_min', 0)}..{bounds.get('z_max', 0)}] mm"
        if bounds
        else "-"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>工艺作业指导书 - {_esc(sheet.part_name)}</title>
<style>
  @page {{ size: A4; margin: 12mm; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif; color: #0f172a; margin: 0; padding: 18px; background: #fff; font-size: 12px; }}
  .header {{ display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 2px solid #0f172a; padding-bottom: 8px; margin-bottom: 12px; }}
  .title {{ font-size: 20px; font-weight: 700; }}
  .sub {{ color: #475569; font-size: 11px; }}
  .grid {{ display: grid; grid-template-columns: 1.25fr 1fr; gap: 12px; margin-bottom: 12px; }}
  .card {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 10px; background: #f8fafc; }}
  .card h3 {{ margin: 0 0 8px 0; font-size: 13px; border-left: 3px solid #2563eb; padding-left: 6px; }}
  .kv {{ display: grid; grid-template-columns: 110px 1fr; row-gap: 4px; }}
  .kv .k {{ color: #475569; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
  .bold {{ font-weight: 700; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 11.5px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5px 7px; text-align: left; }}
  th {{ background: #e2e8f0; font-weight: 600; }}
  ul, ol {{ margin: 0; padding-left: 18px; line-height: 1.55; }}
  .print-btn {{ padding: 6px 14px; background: #0f172a; color: #fff; border: none; border-radius: 4px; cursor: pointer; font-size: 12px; }}
  @media print {{ .no-print {{ display: none; }} body {{ padding: 0; }} }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <div class="title">智铣工坊 · 数控加工工艺作业指导书（Setup Sheet）</div>
      <div class="sub">零件：{_esc(sheet.part_name)} ｜ 生成时间：{_esc(now_str)} ｜ 预计总工时：{total_min} min ｜ 换刀次数：{plan.tool_changes_count}</div>
    </div>
    <button class="print-btn no-print" onclick="window.print()">打印 / 另存 PDF</button>
  </div>

  <div class="grid">
    <div class="card">
      <h3>一、机床、毛坯与装夹基准</h3>
      <div class="kv">
        <span class="k">目标机床：</span><span>{_esc(sheet.machine_name)}</span>
        <span class="k">工件材料：</span><span>{_esc(sheet.material_name)}</span>
        <span class="k">毛坯规格：</span><span>{_esc(sheet.stock_size_text)}</span>
        <span class="k">成品尺寸：</span><span>{_esc(sheet.part_size_text)}</span>
        <span class="k">对刀零点：</span><span class="bold">{_esc(sheet.origin_desc)}</span>
        <span class="k">换刀模式：</span><span>{_esc(sheet.tool_change_mode_desc)}</span>
        <span class="k">最小夹持余高：</span><span class="mono">{sheet.min_vise_clearance_mm:g} mm</span>
        <span class="k">NC 行程极值：</span><span class="mono">{_esc(bounds_txt)}</span>
      </div>
    </div>
    <div class="card" style="text-align:center;">
      <h3 style="text-align:left;">二、零点与装夹禁区俯视简图</h3>
      <svg viewBox="0 0 {vb_w:.1f} {vb_h:.1f}" style="max-height:165px;width:100%;">
        <rect x="{pad:.1f}" y="{pad:.1f}" width="{sx:.1f}" height="{sy:.1f}" fill="none" stroke="#64748b" stroke-width="1" stroke-dasharray="4,2"/>
        {part_shape_svg}
        {''.join(fix_rects)}
        <circle cx="{ox_svg:.1f}" cy="{oy_svg:.1f}" r="3.2" fill="#dc2626"/>
        <line x1="{ox_svg - 8:.1f}" y1="{oy_svg:.1f}" x2="{ox_svg + 8:.1f}" y2="{oy_svg:.1f}" stroke="#dc2626" stroke-width="1"/>
        <line x1="{ox_svg:.1f}" y1="{oy_svg - 8:.1f}" x2="{ox_svg:.1f}" y2="{oy_svg + 8:.1f}" stroke="#dc2626" stroke-width="1"/>
      </svg>
      <div class="sub">虚线=毛坯，蓝区=成品，红框=压板/虎钳禁区，红十字=X0 Y0 对刀零点</div>
    </div>
  </div>

  <div class="card" style="margin-bottom:12px;">
    <h3>三、按顺序装刀清单（Tool List）</h3>
    <table>
      <thead><tr><th>刀号</th><th>刀具名称</th><th>直径</th><th>最小悬伸</th><th>主轴转速</th><th>加工部位</th></tr></thead>
      <tbody>{tool_rows}</tbody>
    </table>
  </div>

  <div class="card" style="margin-bottom:12px;">
    <h3>四、工序加工清单（Operations）</h3>
    <table>
      <thead><tr><th>序</th><th>特征</th><th>工序策略</th><th>刀号</th><th>转速/进给</th><th>切深/行距</th><th>预计耗时</th></tr></thead>
      <tbody>{op_rows}</tbody>
    </table>
  </div>

  <div class="grid">
    <div class="card">
      <h3>五、首件必检尺寸表（FAI）</h3>
      <ul>{qc_html}</ul>
    </div>
    <div class="card">
      <h3>六、车间安全与操机注意事项</h3>
      <ol>{rem_html}</ol>
    </div>
  </div>
</body>
</html>
"""
