import * as THREE from 'three';
import type { ToolItem } from '../types/cnc';

export interface ToolAssemblyHandle {
  root: THREE.Group;
  spinGroup: THREE.Group;
}

/** 释放 Three.js Group 下全部几何体与材质，防止切换刀具时显存泄漏 */
export function disposeObject3D(obj: THREE.Object3D): void {
  obj.traverse((child) => {
    const mesh = child as THREE.Mesh;
    if (mesh.geometry) {
      mesh.geometry.dispose();
    }
    if (mesh.material) {
      if (Array.isArray(mesh.material)) {
        mesh.material.forEach((m) => m.dispose());
      } else {
        mesh.material.dispose();
      }
    }
  });
}

function getCoatingColor(tool: ToolItem): { primary: string; flute: string; metalness: number; roughness: number } {
  const coat = (tool.coating || '').toLowerCase();
  if (coat.includes('altin') || coat.includes('tialn')) {
    return { primary: '#574e68', flute: '#7c6f94', metalness: 0.85, roughness: 0.24 };
  }
  if (coat.includes('tisin') || coat.includes('tin') || coat.includes('gold')) {
    return { primary: '#c28e2c', flute: '#eab308', metalness: 0.88, roughness: 0.2 };
  }
  if (tool.suitable_for_steel) {
    return { primary: '#9a7b4f', flute: '#c69c5b', metalness: 0.84, roughness: 0.24 };
  }
  return { primary: '#cbd5e1', flute: '#f1f5f9', metalness: 0.9, roughness: 0.18 };
}

/**
 * 真·参数化螺旋凹槽切削刃几何生成器（替代外贴圆柱细管）：
 * - 按真实立铣刀 / 麻花钻横截面（陡峭前角 → 深凹排屑槽底 → 平滑爬升至光亮外圆刃带）沿轴向螺旋扫掠；
 * - 严格按刃数 fluteCount（1~8 刃）生成真实凹槽：2 刃麻花钻、3 刃铝用刀、4/6 刃钢用立铣刀肉眼根根分明；
 * - 顶点着色自动区分深色排屑槽底与高光金属刃带，旋转时真实工业金属质感极强。
 */
function buildFlutedToolBodyGeometry(opts: {
  radius: number;
  height: number;
  fluteCount: number;
  helixTurns: number;
  coreRatio: number; // 芯径比例：麻花钻 ~0.52，2刃立铣 ~0.58，4刃立铣 ~0.66
  landColor: THREE.Color;
  gulletColor: THREE.Color;
  taperTop?: boolean; // 顶部是否平滑收尾过渡回全圆刀柄
  bottomShape?: 'flat' | 'ball' | 'drill_tip';
  tipHeight?: number;
}): THREE.BufferGeometry {
  const {
    radius,
    height,
    fluteCount,
    helixTurns,
    coreRatio,
    landColor,
    gulletColor,
    taperTop = true,
    bottomShape = 'flat',
    tipHeight = 0,
  } = opts;
  const nFlutes = Math.max(1, Math.min(8, Math.round(fluteCount)));
  const radialSegs = Math.max(36, nFlutes * 14);
  const heightSegs = Math.max(18, Math.min(40, Math.round(height * 1.4)));
  const cols = radialSegs + 1;
  const rows = heightSegs + 1;

  const positions = new Float32Array(rows * cols * 3);
  const colors = new Float32Array(rows * cols * 3);
  const indices: number[] = [];

  // 周期 [0..1) 内的真实刀刃横截面：0..0.14 陡峭前角下切槽底 -> 0.14..0.58 深凹排屑槽 -> 0.58..0.82 后角爬升 -> 0.82..1.0 光亮外圆刃带
  const evalFluteProfile = (u: number): { rFactor: number; shine: number } => {
    const phase = ((u % 1) + 1) % 1;
    if (phase < 0.12) {
      // 陡峭前刀面：从外圆刃尖快速切入槽底
      const t = phase / 0.12;
      const ease = t * t;
      return { rFactor: 1.0 - (1.0 - coreRatio) * ease, shine: 1.0 - ease * 0.85 };
    }
    if (phase < 0.55) {
      // 圆弧排屑槽底（最深处）
      const t = (phase - 0.12) / 0.43;
      const dip = Math.sin(t * Math.PI);
      const rf = coreRatio + (1.0 - coreRatio) * 0.16 * (1.0 - dip);
      return { rFactor: rf, shine: 0.12 + 0.1 * (1.0 - dip) };
    }
    if (phase < 0.84) {
      // 刀背后角平滑爬升回外圆
      const t = (phase - 0.55) / 0.29;
      const ease = t * (2 - t);
      return { rFactor: coreRatio + (1.0 - coreRatio) * (0.16 + 0.84 * ease), shine: 0.22 + 0.72 * ease };
    }
    // 锋利光亮的外圆刃带 (Cutting Land)
    return { rFactor: 1.0, shine: 1.0 };
  };

  for (let iy = 0; iy < rows; iy++) {
    const v = iy / heightSegs;
    const y = v * height;

    // 外包络半径随高度变化（平底 / 球头半球 / 118° 钻尖）
    let envR = radius;
    if (bottomShape === 'ball' && y < radius) {
      const dy = radius - y;
      envR = Math.sqrt(Math.max(0.0004, radius * radius - dy * dy));
    } else if (bottomShape === 'drill_tip' && tipHeight > 0 && y < tipHeight) {
      envR = Math.max(0.06, radius * (y / tipHeight));
    }

    // 顶部最后 12% 平滑收槽过渡到圆柱刀柄（真实刀具退刀槽效果）
    let grooveWeight = 1.0;
    if (taperTop && v > 0.86) {
      grooveWeight = Math.max(0, 1.0 - (v - 0.86) / 0.14);
    }
    if (bottomShape === 'ball' && y < radius * 0.22) {
      grooveWeight *= y / (radius * 0.22);
    }
    if (bottomShape === 'drill_tip' && tipHeight > 0 && y < tipHeight * 0.2) {
      grooveWeight *= 0.35 + 0.65 * (y / (tipHeight * 0.2));
    }

    const twistAngle = v * helixTurns * Math.PI * 2;
    for (let ix = 0; ix < cols; ix++) {
      const uTheta = ix / radialSegs;
      const theta = uTheta * Math.PI * 2;
      const flutePhase = ((theta - twistAngle) / (Math.PI * 2)) * nFlutes;
      const { rFactor, shine } = evalFluteProfile(flutePhase);
      const effFactor = 1.0 - (1.0 - rFactor) * grooveWeight;
      const rr = envR * effFactor;

      const idx = iy * cols + ix;
      const o = idx * 3;
      positions[o] = Math.cos(theta) * rr;
      positions[o + 1] = y;
      positions[o + 2] = Math.sin(theta) * rr;

      const sMix = 1.0 - (1.0 - shine) * grooveWeight;
      colors[o] = gulletColor.r + (landColor.r - gulletColor.r) * sMix;
      colors[o + 1] = gulletColor.g + (landColor.g - gulletColor.g) * sMix;
      colors[o + 2] = gulletColor.b + (landColor.b - gulletColor.b) * sMix;
    }
  }

  for (let iy = 0; iy < heightSegs; iy++) {
    for (let ix = 0; ix < radialSegs; ix++) {
      const a = iy * cols + ix;
      const b = a + 1;
      const c = (iy + 1) * cols + ix;
      const d = c + 1;
      indices.push(a, c, b);
      indices.push(b, c, d);
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  return geo;
}

/** 构建真实工业 BT40 或桌面 ER16 刀柄组件，起始高度为 stickout */
function addSpindleHolder(
  spinGroup: THREE.Group,
  shankRadius: number,
  stickout: number,
  machineCategory: 'industrial' | 'desktop',
): void {
  const darkChuckMat = new THREE.MeshStandardMaterial({
    color: '#1f2633',
    metalness: 0.78,
    roughness: 0.3,
  });
  const brushedSteelMat = new THREE.MeshStandardMaterial({
    color: '#94a3b8',
    metalness: 0.88,
    roughness: 0.22,
  });
  const blackOxideMat = new THREE.MeshStandardMaterial({
    color: '#11161f',
    metalness: 0.68,
    roughness: 0.4,
  });

  if (machineCategory === 'desktop') {
    // 桌面机 FluidNC：ER11/ER16 纯圆锁紧螺母 + 银色电主轴夹头
    const colletR = Math.max(shankRadius + 1.5, 5.5);
    const nutR = Math.max(colletR + 3.0, 9.5);
    const collet = new THREE.Mesh(new THREE.CylinderGeometry(colletR, shankRadius + 0.6, 5, 48), brushedSteelMat);
    collet.position.y = stickout + 2.5;
    spinGroup.add(collet);

    // 原为 6 边六角螺母，旋转时棱角一明一暗看着跳；改用 64 段纯圆锁紧螺母
    const roundNut = new THREE.Mesh(new THREE.CylinderGeometry(nutR, nutR * 0.95, 11, 64), blackOxideMat);
    roundNut.position.y = stickout + 10.5;
    spinGroup.add(roundNut);

    const nose = new THREE.Mesh(new THREE.CylinderGeometry(nutR * 0.88, nutR * 0.88, 16, 48), brushedSteelMat);
    nose.position.y = stickout + 24;
    spinGroup.add(nose);
    return;
  }

  // 工业三菱加工中心：精密 ER32 弹簧夹头 + BT40 带 V 型换刀槽刀柄
  const colletR = Math.max(shankRadius + 1.8, 7.5);
  const nutR = Math.max(colletR + 4.5, 13.5);

  const colletNose = new THREE.Mesh(
    new THREE.CylinderGeometry(colletR, Math.max(shankRadius + 0.5, 3.2), 6, 48),
    brushedSteelMat,
  );
  colletNose.position.y = stickout + 3;
  spinGroup.add(colletNose);

  // ER 锁紧螺母（纯圆，高分段避免旋转时出现棱角）
  const erNut = new THREE.Mesh(new THREE.CylinderGeometry(nutR, nutR * 0.9, 13, 64), blackOxideMat);
  erNut.position.y = stickout + 12.5;
  spinGroup.add(erNut);

  // 刀柄锥身
  const bodyR = Math.max(nutR + 2.5, 16);
  const body = new THREE.Mesh(new THREE.CylinderGeometry(bodyR, nutR * 0.92, 14, 64), darkChuckMat);
  body.position.y = stickout + 26;
  spinGroup.add(body);

  // BT40 标志性法兰环 + V 槽
  const flangeLower = new THREE.Mesh(new THREE.CylinderGeometry(bodyR + 5, bodyR + 5, 4.5, 64), brushedSteelMat);
  flangeLower.position.y = stickout + 35.2;
  spinGroup.add(flangeLower);

  const vGroove = new THREE.Mesh(new THREE.CylinderGeometry(bodyR + 2.2, bodyR + 2.2, 3.0, 64), darkChuckMat);
  vGroove.position.y = stickout + 39.0;
  spinGroup.add(vGroove);

  const flangeUpper = new THREE.Mesh(new THREE.CylinderGeometry(bodyR + 5, bodyR + 5, 5.0, 64), brushedSteelMat);
  flangeUpper.position.y = stickout + 43.0;
  spinGroup.add(flangeUpper);
}

/**
 * 根据实体刀库中的真实刀具参数（类型、直径、刃数、刃长、悬伸、V角、刀尖宽、涂层）
 * 动态构建 1:1 比例的三维真实刀具模型，刀尖底部严格对齐局部 y = 0。
 */
export function buildRealisticToolAssembly(
  tool: ToolItem | null,
  machineCategory: 'industrial' | 'desktop' = 'industrial',
): ToolAssemblyHandle {
  const root = new THREE.Group();
  const spinGroup = new THREE.Group();
  root.add(spinGroup);

  const t: ToolItem = tool ?? {
    id: 'fallback',
    t_number: 1,
    name: 'Ø8 立铣刀',
    type: 'end_mill',
    diameter: 8,
    flutes: 4,
    flute_length: 22,
    stickout: 30,
    material: '硬质合金',
    coating: 'AlTiN',
    suitable_for_steel: true,
    notes: '',
  };

  const d = Math.max(0.8, t.diameter);
  const r = d / 2;
  const stickout = Math.max(12, Math.min(75, t.stickout || 26));
  const fluteLen = Math.max(4, Math.min(stickout - 2, t.flute_length || 16));
  const coat = getCoatingColor(t);

  const flutedMat = new THREE.MeshStandardMaterial({
    vertexColors: true,
    metalness: coat.metalness,
    roughness: coat.roughness,
    side: THREE.DoubleSide,
  });
  const landColor = new THREE.Color(coat.flute);
  const gulletColor = new THREE.Color(coat.primary).multiplyScalar(0.55);
  const fluteHighlightMat = new THREE.MeshStandardMaterial({
    color: coat.flute,
    metalness: 0.9,
    roughness: 0.16,
  });
  const carbideShankMat = new THREE.MeshStandardMaterial({
    color: '#c8d1dc',
    metalness: 0.88,
    roughness: 0.22,
  });

  if (t.type === 'face_mill') {
    // ===== 面铣刀盘：大直径深灰钢盘体 + 5 颗金色硬质合金可转位刀片 + 刀盘芯轴 =====
    const headH = Math.min(18, Math.max(11, fluteLen + 8));
    const headMat = new THREE.MeshStandardMaterial({
      color: '#334155',
      metalness: 0.84,
      roughness: 0.28,
    });
    const insertMat = new THREE.MeshStandardMaterial({
      color: '#f59e0b',
      metalness: 0.92,
      roughness: 0.16,
    });

    // 主盘体（底面留 0.8mm 给刀片突出刃口）
    const body = new THREE.Mesh(
      new THREE.CylinderGeometry(r * 0.97, r * 0.92, headH - 0.8, 36),
      headMat,
    );
    body.position.y = 0.8 + (headH - 0.8) / 2;
    spinGroup.add(body);

    // 底部防撞护盖螺帽
    const cap = new THREE.Mesh(new THREE.CylinderGeometry(r * 0.34, r * 0.34, 2.2, 20), carbideShankMat);
    cap.position.y = 1.6;
    spinGroup.add(cap);

    // 均布可转位金色硬质合金刀片（真正对齐 y = 0 切削底面）
    const insertCount = Math.max(4, Math.min(8, t.flutes || 5));
    const insW = Math.max(3.5, Math.min(8, r * 0.34));
    const insH = Math.max(4.5, Math.min(8.5, headH * 0.48));
    const insT = Math.max(1.8, r * 0.14);
    for (let i = 0; i < insertCount; i++) {
      const a = (i / insertCount) * Math.PI * 2;
      const ins = new THREE.Mesh(new THREE.BoxGeometry(insW, insH, insT), insertMat);
      const radPos = r - insW * 0.35;
      ins.position.set(Math.cos(a) * radPos, insH / 2, Math.sin(a) * radPos);
      ins.rotation.y = -a + 0.28;
      spinGroup.add(ins);
    }

    // 芯轴连接到 BT40
    const arborR = Math.min(13, Math.max(8, r * 0.42));
    const arborLen = Math.max(8, stickout - headH);
    const arbor = new THREE.Mesh(new THREE.CylinderGeometry(arborR, arborR, arborLen, 24), carbideShankMat);
    arbor.position.y = headH + arborLen / 2;
    spinGroup.add(arbor);

    addSpindleHolder(spinGroup, arborR, headH + arborLen, machineCategory);
  } else if (t.type === 'drill' || t.type === 'center_drill') {
    // ===== 真·麻花钻 / 中心钻：118° 钻尖 + 一体成型 2 刃深凹螺旋排屑槽 + 亮钢柄部 =====
    const halfAngle = (59 * Math.PI) / 180;
    const tipH = Math.max(0.8, r / Math.tan(halfAngle));
    const drillFlutes = Math.max(2, Math.min(3, t.flutes || 2));
    const totalFluteH = Math.max(tipH + 4, fluteLen);
    const drillGeo = buildFlutedToolBodyGeometry({
      radius: r,
      height: totalFluteH,
      fluteCount: drillFlutes,
      helixTurns: Math.max(1.1, totalFluteH / (d * 1.65)),
      coreRatio: 0.50,
      landColor,
      gulletColor,
      taperTop: true,
      bottomShape: 'drill_tip',
      tipHeight: tipH,
    });
    spinGroup.add(new THREE.Mesh(drillGeo, flutedMat));

    const shankH = Math.max(4, stickout - totalFluteH);
    const shank = new THREE.Mesh(new THREE.CylinderGeometry(r, r, shankH, 24), carbideShankMat);
    shank.position.y = totalFluteH + shankH / 2;
    spinGroup.add(shank);

    addSpindleHolder(spinGroup, r, totalFluteH + shankH, machineCategory);
  } else if (t.type === 'v_bit' || t.type === 'chamfer_mill') {
    // ===== V 型雕刻尖刀 / 倒角刀：精确按 v_angle_deg 计算锥高 + 按刃数生成真实凹槽刃口 =====
    const vAngle = Math.max(15, Math.min(120, t.v_angle_deg || (t.type === 'chamfer_mill' ? 90 : 60)));
    const halfRad = ((vAngle / 2) * Math.PI) / 180;
    const tipR = Math.max(0.08, (t.tip_diameter ?? (t.type === 'chamfer_mill' ? 0.5 : 0.2)) / 2);
    const coneH = Math.max(1.5, Math.min(fluteLen, (r - tipR) / Math.tan(halfRad)));

    const cone = new THREE.Mesh(
      new THREE.CylinderGeometry(r, tipR, coneH, 28),
      fluteHighlightMat,
    );
    cone.position.y = coneH / 2;
    spinGroup.add(cone);

    const vFlutes = Math.max(2, Math.min(4, t.flutes || (t.type === 'chamfer_mill' ? 3 : 2)));
    const edgeMat = new THREE.MeshStandardMaterial({ color: '#1e293b', metalness: 0.72, roughness: 0.32 });
    for (let i = 0; i < vFlutes; i++) {
      const a = (i / vFlutes) * Math.PI * 2;
      const groove = new THREE.Mesh(new THREE.BoxGeometry(Math.max(0.22, r * 0.24), coneH * 0.92, r * 0.42), edgeMat);
      groove.position.set(Math.cos(a) * (r * 0.42), coneH * 0.52, Math.sin(a) * (r * 0.42));
      groove.rotation.y = a;
      spinGroup.add(groove);
    }

    const shankH = Math.max(6, stickout - coneH);
    const shank = new THREE.Mesh(new THREE.CylinderGeometry(r, r, shankH, 24), carbideShankMat);
    shank.position.y = coneH + shankH / 2;
    spinGroup.add(shank);

    addSpindleHolder(spinGroup, r, coneH + shankH, machineCategory);
  } else if (t.type === 'ball_mill') {
    // ===== 真·球头刀：一体成型半球 R 刀尖 + 真实螺旋排屑槽 + 标准过渡锥柄 =====
    const ballFlutes = Math.max(2, Math.min(4, t.flutes || 2));
    const ballTotalH = Math.max(r + 3, fluteLen);
    const ballGeo = buildFlutedToolBodyGeometry({
      radius: r,
      height: ballTotalH,
      fluteCount: ballFlutes,
      helixTurns: Math.max(0.85, ballTotalH / (d * 2.2)),
      coreRatio: ballFlutes <= 2 ? 0.56 : 0.64,
      landColor,
      gulletColor,
      taperTop: true,
      bottomShape: 'ball',
    });
    spinGroup.add(new THREE.Mesh(ballGeo, flutedMat));

    const shankR = Math.max(r, (t.shank_diameter ? t.shank_diameter / 2 : 0), d < 4 ? 2.0 : r);
    const neckH = shankR > r + 0.1 ? 3.5 : 0;
    if (neckH > 0) {
      const neck = new THREE.Mesh(new THREE.CylinderGeometry(shankR, r, neckH, 24), carbideShankMat);
      neck.position.y = ballTotalH + neckH / 2;
      spinGroup.add(neck);
    }
    const shankH = Math.max(5, stickout - ballTotalH - neckH);
    const shank = new THREE.Mesh(new THREE.CylinderGeometry(shankR, shankR, shankH, 24), carbideShankMat);
    shank.position.y = ballTotalH + neckH + shankH / 2;
    spinGroup.add(shank);

    addSpindleHolder(spinGroup, shankR, ballTotalH + neckH + shankH, machineCategory);
  } else {
    // ===== 真·平底立铣刀：按真实刃数（2/3/4/6刃）生成一体深凹螺旋刃体 + 过心底刃 + 光面硬质合金柄 =====
    const emFlutes = Math.max(1, Math.min(8, t.flutes || 4));
    const coreRatio = emFlutes <= 2 ? 0.56 : emFlutes === 3 ? 0.61 : 0.67;
    const emGeo = buildFlutedToolBodyGeometry({
      radius: r,
      height: fluteLen,
      fluteCount: emFlutes,
      helixTurns: Math.max(0.75, fluteLen / (d * 2.4)),
      coreRatio,
      landColor,
      gulletColor,
      taperTop: true,
      bottomShape: 'flat',
    });
    spinGroup.add(new THREE.Mesh(emGeo, flutedMat));

    // 平底封底面（与刀尖 y = 0 严格对齐）
    const bottomDisc = new THREE.Mesh(
      new THREE.CircleGeometry(r * 0.96, 28).rotateX(Math.PI / 2),
      fluteHighlightMat,
    );
    bottomDisc.position.y = 0.02;
    spinGroup.add(bottomDisc);

    const shankH = Math.max(4, stickout - fluteLen);
    const shank = new THREE.Mesh(new THREE.CylinderGeometry(r, r, shankH, 24), carbideShankMat);
    shank.position.y = fluteLen + shankH / 2;
    spinGroup.add(shank);

    addSpindleHolder(spinGroup, r, stickout, machineCategory);
  }

  return { root, spinGroup };
}
