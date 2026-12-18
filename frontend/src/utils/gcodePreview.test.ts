import { describe, expect, it } from 'vitest';
import { classifyGCodeLine } from '../components/GCodePreview';

describe('G 代码预览语法高亮分类', () => {
  it('快移 / 切削 / 圆弧 / 换刀 / 注释 分类正确', () => {
    expect(classifyGCodeLine('G00 X12.3 Y4.5 Z20.0')).toBe('rapid');
    expect(classifyGCodeLine('G01 X10.0 Y20.0 F480')).toBe('cut');
    expect(classifyGCodeLine('G03 X12.0 Y20.0 I3.0 J0.0 R3')).toBe('arc');
    expect(classifyGCodeLine('T4 M06')).toBe('tool');
    expect(classifyGCodeLine('S4300 M03')).toBe('tool');
    expect(classifyGCodeLine('( 工序 1：型腔开粗 )')).toBe('comment');
    expect(classifyGCodeLine('O1001')).toBe('program');
  });
  it('空行与普通代码不误判', () => {
    expect(classifyGCodeLine('')).toBe('other');
    expect(classifyGCodeLine('G90 G21 G17')).toBe('other');
  });
});
