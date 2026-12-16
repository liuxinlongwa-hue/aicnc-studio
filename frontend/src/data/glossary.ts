export interface GlossaryEntry {
  key: string;
  title: string;
  plain: string;
  effectUp?: string;
  effectDown?: string;
  recommend?: string;
  diagram?: 'step_down' | 'origin_g54' | 'corner_r' | 'helical_bore' | 'tool_change' | 'stock_margin' | 'rapid_z';
}

export const GLOSSARY: Record<string, GlossaryEntry> = {
  stock_allowance: {
    key: 'stock_allowance',
    title: '毛坯尺寸与顶面余量',
    plain: '毛坯就是你买来还没加工的原铁块。A3 钢热轧料表面有一层很硬的黑氧化皮，顶面多留 0.5~1.5mm 先“飞平”，能保护铣刀不崩刃。',
    effectUp: '余量留太大：要多铣好几层，耗时且费刀。',
    effectDown: '余量留太小（或小于料本身不平度）：铣完顶面还会留黑皮没铣干净。',
    recommend: 'A3 钢板料建议长宽比成品大 4mm，顶面留 1.0mm 飞面余量。',
    diagram: 'stock_margin',
  },
  origin_g54: {
    key: 'origin_g54',
    title: '对刀原点（工件坐标系 G54）',
    plain: '告诉机床“图纸里的 X0、Y0、Z0 在实物铁块的哪个位置”。上机时用分中棒/寻边器碰这里并清零。',
    effectUp: '顶面中心适合对称件；顶面左下角或左上角（靠虎钳固定口）最不容易搞反方向。',
    recommend: '新手强烈推荐【成品顶面 · 左下角】，直接在 3D 模型上点击蓝色原点球即可切换。',
    diagram: 'origin_g54',
  },
  tool_change_mode: {
    key: 'tool_change_mode',
    title: '无刀库手动换刀模式',
    plain: '三菱 M60/M70 无刀库和 FluidNC 桌面机需要人手拆装换刀。选对换刀导出方式，是新手防止撞刀最关键的一步。',
    effectUp: '【按刀分文件】：一把刀一个 .nc，换完刀重新对顶面 Z0 再跑下一个程序，绝不会因刀长补 H 设错扎穿工件。',
    effectDown: '【单文件 M00 暂停】：程序中间抬刀停住，换刀后需核对 Z 零点或 H 补偿再按循环启动。',
    recommend: '新手与无刀库机床强烈推荐选【按刀分文件】。',
    diagram: 'tool_change',
  },
  helical_bore: {
    key: 'helical_bore',
    title: '螺旋镗孔 vs 麻花钻啄钻',
    plain: '螺旋镗孔是用比孔小的立铣刀“像走螺旋楼梯一样转圈往下铣出大孔”，不用专门买对应直径的钻头。',
    effectUp: '螺旋镗孔优点：排屑极顺畅、孔更圆、能和型腔共用一把铣刀（少换一次刀），桌面机铣 A3 钢也能扛得住。',
    effectDown: '麻花钻啄钻优点：工业机有对应钻头时打孔更快；但无对应钻头或桌面机硬钻 A3 钢极易闷车断钻。',
    recommend: '在 3D 画布里点中任意孔，即可一键让 AI 切换为螺旋镗孔或修改孔径深度。',
    diagram: 'helical_bore',
  },
  corner_radius: {
    key: 'corner_radius',
    title: '内圆角（R 角）与清根',
    plain: '立铣刀是圆柱形的，铣方形凹槽时四个内角一定会留下圆弧（R 角），且圆角半径必须大于等于铣刀半径。',
    effectUp: 'R 角越大：能用更粗壮的铣刀（如 Ø6/Ø10）一刀搞定，刚性好、不易震刀，少换一把小刀。',
    effectDown: 'R 角太小（如 R2）：必须换极细的小刀清角，铣 A3 钢极易震刀断刀，还增加一次手动换刀。',
    recommend: '若装配允许，建议内 R 角 ≥ 3.5mm（可直接用 Ø6 刀顺畅加工）。',
    diagram: 'corner_r',
  },
  step_down: {
    key: 'step_down',
    title: '每层切深（轴向深度 ap）',
    plain: '铣刀每一层往下扎多深。切深决定了刀具和主轴承受的负荷。',
    effectUp: '调太大：A3 钢切削阻力暴增，轻则震刀发响、表面发毛，重则崩刃断刀或桌面机丢步。',
    effectDown: '调太小：很安全，但总切削层数增加、加工时间变长。',
    recommend: 'A3 钢 Ø6 四刃涂层刀：三菱加工中心推荐 1.0~1.5mm；FluidNC 桌面机推荐 0.25~0.4mm。',
    diagram: 'step_down',
  },
  rpm_feed: {
    key: 'rpm_feed',
    title: '主轴转速（S）与进给速度（F）',
    plain: 'S 是主轴每分钟转多少圈（RPM）；F 是刀具每分钟往前走多少毫米（mm/min）。两者必须和材料、刀径匹配。',
    effectUp: '转速过高会烧糊刀刃（尤其 A3 钢）；进给过快会崩刃断刀。',
    effectDown: '进给过慢会让刀刃在 A3 钢表面“干磨蹭”，反而更容易发热粘刀。',
    recommend: '系统已根据您选的材料和机床自动算出安全值，首件试切时可将机床进给倍率打到 50% 听声音微调。',
    diagram: 'step_down',
  },
  feed_finish: {
    key: 'feed_finish',
    title: '精修进给（精修刀路 F）',
    plain: '粗加工把大块材料快速吃掉，最后沿侧壁/底面再走一圈“精修”把表面刮光。精修进给就是这一圈的走刀速度。',
    effectUp: '精修进给太快：表面会留下波纹、震纹；精修进给太慢：光洁度更好但更费时。',
    effectDown: '建议精修进给约为粗加工进给的 60%~75%。',
    recommend: 'A3 钢 Ø6 刀：粗进给 220~280，精修可设 130~180。',
    diagram: 'step_down',
  },
  corner_decel: {
    key: 'corner_decel',
    title: '拐角减速（型腔/槽内 R 角）',
    plain: '刀具转到型腔/槽的内 R 角时，瞬时切削量突然变大，容易震刀。拐角减速就是让刀具在拐角处自动降到精修进给的某个百分比。',
    effectUp: '数值越小（如 45%）拐角越慢越稳，但时间略长；100% 表示不减速。',
    effectDown: 'A3 钢内 R 角接近刀半径时（如 Ø6 刀铣 R3.2 槽），建议拐角减速到 45%。',
    recommend: '系统默认已按内 R 角与刀半径自动算出安全值，一般不需要手动改。',
    diagram: 'corner_r',
  },
  rapid_z: {
    key: 'rapid_z',
    title: '安全抬刀高度（Safe Z）',
    plain: '刀具从一个孔快速移动（G00）到另一个位置前，必须先垂直抬到工件顶面以上这个高度，防止横着撞坏工件或压板。',
    effectUp: '如果有高出工件顶面的压板螺栓，请把安全高度调大到压板上方 15mm 以上。',
    recommend: '三菱工业机默认 Z25mm，FluidNC 桌面机默认 Z15mm。',
    diagram: 'rapid_z',
  },
  multi_select_ai: {
    key: 'multi_select_ai',
    title: '选中 3D 部位让 AI 审查或修改',
    plain: '您可以直接在中间的 3D 模型上点击某个孔、某个型腔或外轮廓（按住 Shift 或打开“多选模式”可一次选中多个部位），再点「AI 审查」或输入白话修改。',
    effectUp: '示例：“把选中的 4 个孔改成 Ø12 深度 18，改螺旋镗孔” 或 “把型腔内 R 角改成 R4 减少换刀”。',
    recommend: '所有修改都会先生成对比补丁，您确认后才同步更新 3D 模型和 G 代码，并支持一键撤销。',
  },
  spindle_power: {
    key: 'spindle_power',
    title: '主轴功率（kW）与转速设置',
    plain: '主轴功率直接决定您的机床“有多大力气切 A3 钢”。设准功率后，系统会自动核算切削负荷，绝不让小功率桌面机强行吃深导致闷车断刀。',
    effectUp: '功率越大（如三菱 7.5kW）：可以安全使用 Ø50 飞面刀盘和更深的开粗层深。',
    effectDown: '功率较小（如 0.8~2.2kW 电主轴）：系统自动压低每层切深、改用小径涂层刀与摆线铣槽保护主轴。',
    recommend: '按您机床铭牌上的实际主轴功率（kW）与最高转速（RPM）填写即可。',
  },
  irregular_stock: {
    key: 'irregular_stock',
    title: '异型毛坯（圆棒 / L型 / 铸锻坯）与找零点',
    plain: '如果毛坯不是方方正正的板料（比如圆棒、割好的异型件或铸锻毛坯），外边缘不规整，绝对不能随便碰外边当零点！',
    effectUp: '圆形棒料：可用顶面正中心分中；铸锻/带基准孔的异型坯：优先用百分表/寻边器打「主基准孔圆心」当 X0 Y0！',
    recommend: '选择异型毛坯时，顶面飞面余量建议放大到 1.5~2.0mm 避开不平表面和硬氧化皮。',
  },
  cut_direction_wm: {
    key: 'cut_direction_wm',
    title: '顺铣/逆铣 & 降低接刀纹工艺',
    plain: '顺铣时切屑从厚变薄，A3 钢表面更光亮不易粘刀；降接刀纹工艺会在分层开粗留 0.15mm 余量后，用「全刃侧铣 + 圆弧切入切出 + 2.5mm 切向重叠」一刀刮平所有层纹。',
    effectUp: '工业三菱加工中心（滚珠丝杠无间隙）：强烈推荐顺铣 + 开启降接刀纹 + 高精度配合面开「弹簧光刀」。',
    effectDown: '桌面机若丝杠有间隙，开粗可先用逆铣防拉刀，精修再用顺铣。',
    recommend: '系统已按您选的机床自动匹配最佳方向，并在高级参数中可随时微调。',
  },
};
