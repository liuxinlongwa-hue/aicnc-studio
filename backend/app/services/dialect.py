"""控制器方言抽象：把“简单控制器族”、刚性攻丝方言、坐标系旋转支持与控制器短标签集中管理，新增方言只需改这里。"""
from __future__ import annotations

from typing import Literal

from app.models.schemas import MachineProfile

# 简单控制器族：不支持 G81/G83 固定循环与 G41/G42/G43 刀补，后处理会展开啄钻并禁用刀补。
# Siemens 840D 在 ISO 模式下也按此处理（用 ; 注释、G71 公制，禁用 Fanuc 风格固定循环/刀补）。
SIMPLE_CONTROLLERS = ("fluidnc", "grbl", "siemens_840d")

# 支持原生 G68 / G69 坐标系旋转的控制器（LinuxCNC / FluidNC / GRBL / Siemens 需在后处理阶段做 2D 数学预旋转）
G68_ROTATION_CONTROLLERS = ("mitsubishi_m60_m70", "mitsubishi_atc", "fanuc", "haas", "syntec", "mach3")

# 需要 M05 停主轴 + M29 Sxxx + G84 的刚性攻丝控制器族
M29_RIGID_TAP_CONTROLLERS = ("mitsubishi_m60_m70", "mitsubishi_atc", "fanuc", "syntec")

RigidTapStyle = Literal["m29_g84", "haas_g84", "linuxcnc_g33_1", "floating_g84", "none"]


def is_simple_controller(machine: MachineProfile) -> bool:
    return machine.controller in SIMPLE_CONTROLLERS


def supports_g68_rotation(machine: MachineProfile) -> bool:
    return machine.controller in G68_ROTATION_CONTROLLERS


def rigid_tap_style(machine: MachineProfile) -> RigidTapStyle:
    """按控制器方言返回刚性攻丝代码风格，避免对 Haas / LinuxCNC / Mach3 误发 M29 报警。"""
    if not machine.supports_canned_cycles or is_simple_controller(machine):
        return "none"
    c = machine.controller
    if c in M29_RIGID_TAP_CONTROLLERS:
        return "m29_g84"
    if c == "haas":
        return "haas_g84"
    if c == "linuxcnc":
        return "linuxcnc_g33_1"
    if c == "mach3":
        return "floating_g84"
    return "m29_g84"


def controller_tag(machine: MachineProfile, atc: bool = False) -> str:
    c = machine.controller
    if c in ("mitsubishi_m60_m70", "mitsubishi_atc"):
        return "M80_ATC" if atc else "M70"
    return {
        "fluidnc": "FluidNC",
        "grbl": "GRBL",
        "fanuc": "FANUC",
        "haas": "HAAS",
        "syntec": "SYNTEC",
        "siemens_840d": "SIEMENS",
        "linuxcnc": "LinuxCNC",
        "mach3": "MACH3",
    }.get(c, "CNC")
