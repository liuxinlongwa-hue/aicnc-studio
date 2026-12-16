import { driver } from 'driver.js';
import 'driver.js/dist/driver.css';

export function startOnboardingTour(callbacks: {
  onGoToStep: (step: number) => void;
  onDemoSelectFeatures: () => void;
}) {
  const d = driver({
    showProgress: true,
    animate: true,
    allowClose: true,
    popoverClass: 'aicnc-tour-popover',
    nextBtnText: '下一步',
    prevBtnText: '上一步',
    doneBtnText: '开始使用',
    progressText: '{{current}} / {{total}}',
    steps: [
      {
        element: '#tour-stepper',
        popover: {
          title: '5 阶段精密工作流',
          description:
            '按顶部 1 → 5 步完成从建模到上机：大白话建模/雕刻/导入 STEP → 选三菱或 FluidNC 机床 → 自动查刀与工艺 → 3D DRO 仿真体检 → 后处理导出。',
          side: 'bottom',
          align: 'center',
        },
      },
      {
        element: '#tour-import-cards',
        popover: {
          title: '大白话建模 · 文字/图片雕刻 · 图纸/STEP 导入',
          description:
            '直接用大白话告诉 AI 毛坯多大、飞面多少、哪里钻孔/铣槽/R角/螺旋镗孔或刻字，系统分阶段实时构建 3D 实体；也可上传图片做 V 型尖刀阴刻或 3D 浮雕。',
          side: 'left',
          align: 'start',
        },
      },
      {
        element: '#tour-viewport',
        popover: {
          title: 'Fusion 360 金属 3D 视口 + 点选部位 AI 审查',
          description:
            '支持实体 / 透视 / 线框切换与 Fusion 360 触控板手势。直接在模型或左侧工程浏览器里点选任意孔、槽或雕刻图层，按 Shift 多选后即可让 AI 审查或改尺寸。',
          side: 'right',
          align: 'center',
        },
        onHighlighted: () => {
          callbacks.onDemoSelectFeatures();
        },
      },
      {
        element: '#tour-tool-btn',
        popover: {
          title: '实装实体刀库（含雕刻尖刀与球头刀）',
          description:
            '系统只会使用刀库里的真实刀具排工艺：大孔自动螺旋镗孔，文字/图片自动匹配 60° V 型尖刀或 R1 球头刀并保护钢件切深与高转速。',
          side: 'bottom',
          align: 'end',
        },
      },
      {
        element: '#tour-ai-settings-btn',
        popover: {
          title: '统一多模态 AI 引擎配置',
          description:
            '已接入 DeepSeek 等统一多模态接口，同时支持 OpenAI / 通义千问 / 本地 Ollama；无外网时也可离线使用内置 CNC 工艺与解析引擎。',
          side: 'bottom',
          align: 'end',
        },
      },
      {
        element: '#tour-next-btn',
        popover: {
          title: '继续下一步：配置机床、主轴功率与装夹防撞',
          description:
            '点击这里进入第 2 步，选择三菱 M60/M70（无刀库自动按刀分程序）或 FluidNC，并设置虎钳/压板防撞与异形毛坯对刀原点。',
          side: 'top',
          align: 'end',
        },
      },
    ],
  });

  callbacks.onGoToStep(1);
  d.drive();
}
