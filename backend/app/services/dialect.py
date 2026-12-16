"""控制器方言抽象：把“简单控制器族”与控制器短标签集中管理，新增方言只需改这里。"""
from __future__ import annotations

from app.models.schemas import MachineProfile

# 简单控制器族：不支持 G81/G83 固定循环与 G41/G42/G43 刀补，后处理会展开啄钻并禁用刀补。
# Siemens 840D 在 ISO 模式下也按此处理（用 ; 注释、G71 公制，禁用 Fanuc 风格固定循环/刀补）。
SIMPLE_CONTROLLERS = ("fluidnc", "grbl", "siemens_840d")


def is_simple_controller(machine: MachineProfile) -> bool:
    return machine.controller in SIMPLE_CONTROLLERS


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
