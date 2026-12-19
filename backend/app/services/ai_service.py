from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv

from app.data.presets import DEFAULT_BLANK_PART, MATERIALS
from app.services.sketch_solver import solve_sketch_constraints
from app.services.feature_links import propagate_feature_links
from app.models.schemas import (
    AIChatTurn,
    AIOpParamRecommendation,
    AIOptimizeParamsResponse,
    AIProviderConfig,
    AISuggestedTool,
    AISketchAssistResponse,
    AITestResponse,
    ClarificationOption,
    ClarificationPrompt,
    FeatureItem,
    FeaturePatch,
    FeatureReviewFinding,
    FeatureReviewResponse,
    ImageAnalyzeResponse,
    MachineProfile,
    MaterialPreset,
    MentionRef,
    OperationOverride,
    OperationPlan,
    PartModel,
    SelectedGeomRef,
    SketchEntity,
    SketchConstraint,
    TextToCADResponse,
    ToolItem,
)
from app.services.cad_compiler import (
    _clip_polygon_to_rect,
    apply_atomic_operations,
    build_rotated_slot_polygon,
    compile_parametric_spec,
    verify_and_repair_part_consistency,
)

# 启动时自动加载 backend/.env
_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(_ENV_PATH, override=False)

VALID_MATERIAL_IDS = (
    "a3_steel",
    "steel_45",
    "ss_304",
    "ss_316",
    "steel_40cr",
    "ti_tc4",
    "cast_iron",
    "al_6061",
    "al_7075",
    "al_6063",
    "peek",
    "brass_h59",
    "pom",
    "acrylic",
    "wood_hard",
    "wood_mdf",
)

def _material_std_ctx(material: MaterialPreset) -> dict:
    """AI 上下文用的材料标准切削数据：线速/每齿进给/推荐刃数/推荐刀具 + 切深切宽比例。"""
    return {
        "name": material.name,
        "code": material.code,
        "vc_carbide_m_min": material.vc_carbide_m_min,
        "vc_drill_m_min": material.vc_drill_m_min,
        "fz_base_mm": material.fz_base_mm,
        "ap_ratio_industrial": material.ap_ratio_industrial,
        "ae_ratio_industrial": material.ae_ratio_industrial,
        "ap_ratio_desktop": material.ap_ratio_desktop,
        "ae_ratio_desktop": material.ae_ratio_desktop,
        "specific_cutting_force_kc": material.specific_cutting_force_kc,
        "recommended_flutes": material.recommended_flutes,
        "recommended_tool": material.recommended_tool,
        "vc_range_text": material.vc_range_text,
        "fz_range_text": material.fz_range_text,
    }


def _material_catalog_text() -> str:
    """AI 建模提示词里的材料目录（自动从 MATERIALS 生成，新增材料不会漏）。"""
    return " | ".join(
        f"{m.id}({m.name} · {m.recommended_flutes or '—'} · 线速 {m.vc_carbide_m_min:g} m/min · 每齿进给 {m.fz_base_mm:g} mm)"
        for m in MATERIALS.values()
    )


PROVIDER_DEFAULT_URLS = {
    "deepseek": "https://api.deepseek.com",
    "openai": "https://api.openai.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    "ollama": "http://127.0.0.1:11434/v1",
}


def get_server_default_ai_config() -> AIProviderConfig:
    """从 backend/.env 读取服务端默认统一多模态模型配置。"""
    load_dotenv(_ENV_PATH, override=True)
    provider = os.getenv("AI_PROVIDER", "deepseek").strip() or "deepseek"
    base_url = os.getenv("AI_BASE_URL", PROVIDER_DEFAULT_URLS.get(provider, "https://api.deepseek.com")).strip()
    api_key = os.getenv("AI_API_KEY", "").strip()
    model = os.getenv("AI_MODEL", "deepseek-flash").strip() or "deepseek-flash"
    effort = os.getenv("AI_REASONING_EFFORT", "high").strip().lower()
    if effort not in ("low", "medium", "high"):
        effort = "high"
    return AIProviderConfig(
        provider=provider,  # type: ignore[arg-type]
        base_url=base_url,
        api_key=api_key,
        model=model,
        temperature=0.15,
        reasoning_effort=effort,  # type: ignore[arg-type]
    )


def get_ai_status_summary() -> dict:
    cfg = get_server_default_ai_config()
    key = cfg.api_key
    masked = f"{key[:7]}...{key[-4:]}" if len(key) >= 12 else ("已配置" if key else "")
    return {
        "server_configured": bool(key or cfg.provider == "ollama"),
        "provider": cfg.provider,
        "base_url": cfg.base_url,
        "model": cfg.model,
        "masked_key": masked,
        "reasoning_effort": cfg.reasoning_effort,
    }


def _same_origin(url_a: str, url_b: str) -> bool:
    """两个 Base URL 是否同源（协议 + 主机 + 端口）。

    仅用于判断是否可以把服务端 .env 里的 Key 发给该地址；路径可不同
    （例如 https://api.deepseek.com 与 https://api.deepseek.com/v1 视为同源）。
    """
    try:
        pa, pb = urlsplit((url_a or "").strip()), urlsplit((url_b or "").strip())
        if not pa.scheme or not pb.scheme or not pa.hostname or not pb.hostname:
            return False
        default_a = 443 if pa.scheme.lower() == "https" else 80
        default_b = 443 if pb.scheme.lower() == "https" else 80
        return (
            pa.scheme.lower() == pb.scheme.lower()
            and pa.hostname.lower() == pb.hostname.lower()
            and (pa.port or default_a) == (pb.port or default_b)
        )
    except ValueError:
        return False


def _resolve_effective_config(cfg: Optional[AIProviderConfig]) -> tuple[str, str, str, str, float]:
    """
    解析实际生效的 (provider, base_url, api_key, model, temperature)。
    若前端未填写 api_key 且所选 provider 与服务端 .env 一致、base_url 也与服务端同源，
    才自动使用服务端安全保存的 Key；自定义 base_url 绝不复用服务端 Key，防止 Key 被外发。
    """
    server_cfg = get_server_default_ai_config()
    if cfg is None:
        return (
            server_cfg.provider,
            server_cfg.base_url.rstrip("/"),
            server_cfg.api_key,
            server_cfg.model,
            server_cfg.temperature,
        )

    provider = cfg.provider
    base_url = (cfg.base_url or PROVIDER_DEFAULT_URLS.get(provider, "")).rstrip("/")
    model = cfg.model or ("deepseek-flash" if provider == "deepseek" else "gpt-4o")
    api_key = cfg.api_key.strip()
    if (
        not api_key
        and provider == server_cfg.provider
        and server_cfg.api_key
        and _same_origin(base_url, server_cfg.base_url)
    ):
        api_key = server_cfg.api_key
    return provider, base_url, api_key, model, cfg.temperature


def _reasoning_effort_for(cfg: Optional[AIProviderConfig]) -> str:
    """返回本次调用使用的思考深度（low/medium/high），默认 high。"""
    if cfg is not None:
        eff = str(cfg.reasoning_effort or "high").lower()
    else:
        eff = get_server_default_ai_config().reasoning_effort
    return eff if eff in ("low", "medium", "high") else "high"


# DeepSeek-Flash 的 reasoning_content 与最终 JSON 共用 max_tokens。用户要「十几个、20 个特征」时
# 模型会反复推敲怎么排布，reasoning_effort=high + max_tokens=4096 会把预算全花光 → finish_reason=length、
# content 为空（_extract_json_block 抛 json.decoder.JSONDecodeError: Expecting value）。
# 降档到 low 后 8192 仍可能不够（实测随机再次花光），所以逐档抬预算重试，直到拿到非空/未截断的 JSON。
_DEEPSEEK_RETRY_LADDER: tuple[tuple[str, int], ...] = (
    ("low", 8192),
    ("low", 16384),
    ("low", 32768),
)


def _deepseek_needs_retry(content: str, finish_reason: str) -> bool:
    """content 为空 / finish_reason=length（reasoning 吃光预算或 JSON 被截断）→ 值得升预算重试。"""
    return (not (content or "").strip()) or str(finish_reason or "").lower() == "length"


def _response_finish_reason(data: dict) -> str:
    """取 chat/completions 返回的 finish_reason（缺失时返回空串，不抛异常）。"""
    try:
        return str((data.get("choices") or [{}])[0].get("finish_reason") or "")
    except Exception:
        return ""


def _extract_json_block(text: str) -> dict:
    match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    raw = match.group(1) if match else text.strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1:
        raw = raw[start : end + 1]
    return json.loads(raw)


def _build_history_messages(chat_history: Optional[list[AIChatTurn]], limit: int = 20) -> list[dict]:
    """将跨模块统一多轮记忆转为 OpenAI/DeepSeek messages（自动截取最近 limit 轮并限长防冗余）。"""
    if not chat_history:
        return []
    msgs: list[dict] = []
    for turn in chat_history[-limit:]:
        txt = (turn.content or "").strip()
        if not txt:
            continue
        # 官方多轮对话：完整拼接历史（含 assistant 的回复）→ 固定前缀还能吃到上下文缓存
        msgs.append({"role": turn.role, "content": txt[:1200]})
    return msgs


_AI_MODEL_FEATURE_TYPES = {
    "top_face", "hole", "pocket", "slot", "contour", "boss", "chamfer_edge", "fillet_edge",
    "engrave_text", "engrave_image", "surface_finish", "surface_waterline", "surface_rough",
    "shell", "revolve", "sweep", "loft",
}


def _prune_empty(obj):
    """递归去掉 None / "" / [] / {} 字段（AI 上下文瘦身，省 token）。"""
    if isinstance(obj, dict):
        return {k: _prune_empty(v) for k, v in obj.items() if v not in (None, "", [], {})}
    if isinstance(obj, list):
        return [_prune_empty(v) for v in obj if v not in (None, "", [], {})]
    return obj


def _ai_model_schema_problems(parsed) -> list[str]:
    """AI 建模返回 JSON 的本地结构校验；返回问题列表（空=通过）。

    用途：「报错回喂自修」—— 把这些问题 + 原回复 追加进 messages，让模型只重出修正后的完整 JSON。
    """
    if not isinstance(parsed, dict):
        return ["顶层不是 JSON 对象"]
    if parsed.get("needs_clarification") and isinstance(parsed.get("clarification"), dict):
        return []
    try:
        if float(parsed.get("undo_steps") or 0) > 0 or float(parsed.get("redo_steps") or 0) > 0:
            return []
    except Exception:
        pass
    ops = parsed.get("operations")
    if isinstance(ops, list) and ops:
        return []  # 原子操作协议，交给 apply_atomic_operations 校验
    part = parsed.get("part") if isinstance(parsed.get("part"), dict) else parsed
    probs: list[str] = []
    for k in ("length_x", "width_y", "thickness_z"):
        v = part.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            probs.append(f"{k} 缺失或不是正数（{v!r}）")
    feats = part.get("features")
    if feats is None:
        probs.append("part.features 缺失")
        return probs[:12]
    if not isinstance(feats, list):
        probs.append("part.features 不是数组")
        return probs[:12]
    if not feats:
        probs.append("part.features 是空数组")
        return probs[:12]
    seen = set()
    for i, f in enumerate(feats[:80]):
        if not isinstance(f, dict):
            probs.append(f"features[{i}] 不是对象")
            continue
        t = f.get("type")
        if t not in _AI_MODEL_FEATURE_TYPES:
            probs.append(f"features[{i}] 的 type 未知：{t!r}")
        fid = f.get("id")
        if fid is not None:
            if str(fid) in seen:
                probs.append(f"features[{i}] id 重复：{fid}")
            seen.add(str(fid))
        if t == "hole":
            dv = f.get("diameter")
            if not isinstance(dv, (int, float)) or dv <= 0:
                probs.append(f"features[{i}] hole 缺 diameter")
        if t in ("pocket", "slot"):
            for k in ("length", "width"):
                if not isinstance(f.get(k), (int, float)):
                    probs.append(f"features[{i}] {t} 缺 {k}")
        for k in ("x", "y"):
            if not isinstance(f.get(k), (int, float)):
                probs.append(f"features[{i}] 缺 {k}")
    return probs[:12]


async def _post_chat_completions_with_retry(
    base_url: str,
    api_key: str,
    payload: dict,
    timeout_s: float = 45.0,
    max_retries: int = 2,
) -> httpx.Response:
    """官方最稳定调用封装：强制超时保护 + 429/5xx 指数退避重试。"""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    url = f"{base_url}/chat/completions"
    last_exc: Optional[Exception] = None

    for attempt in range(max_retries + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout_s) as client:
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
                    await asyncio.sleep(0.8 * (2**attempt))
                    continue
                return resp
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries:
                await asyncio.sleep(0.8 * (2**attempt))
            else:
                raise
    assert last_exc is not None
    raise last_exc


async def _post_chat_completions_stream(
    base_url: str,
    api_key: str,
    payload: dict,
    on_delta,
    timeout_s: float = 120.0,
):
    """SSE 流式版 chat/completions：逐块回调 on_delta(text)。返回 (status_code, content, meta)。"""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    url = f"{base_url}/chat/completions"
    p = {**payload, "stream": True}
    parts: list[str] = []
    meta: dict = {}
    async with httpx.AsyncClient(timeout=timeout_s) as client:
        async with client.stream("POST", url, headers=headers, json=p) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", "ignore")
                return resp.status_code, "", {"error": body[:300]}
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                try:
                    j = json.loads(chunk)
                except Exception:
                    continue
                if j.get("model"):
                    meta["model"] = j["model"]
                if j.get("usage"):
                    meta["usage"] = j["usage"]
                ch = j.get("choices") or []
                if not ch:
                    continue
                # finish_reason 必须带回调用方：reasoning 吃光 max_tokens 时 DeepSeek 会返回
                # finish_reason=length + 空 content，只有拿到它才能判断该「升预算重试」还是真出错。
                if ch[0].get("finish_reason"):
                    meta["finish_reason"] = ch[0]["finish_reason"]
                _delta = ch[0].get("delta") or {}
                _rc = _delta.get("reasoning_content") or ""
                if _rc:
                    meta["reasoning_chars"] = int(meta.get("reasoning_chars") or 0) + len(_rc)
                t = _delta.get("content") or ""
                if t:
                    parts.append(t)
                    try:
                        on_delta(t)
                    except Exception:
                        pass
    return 200, "".join(parts), meta


async def test_ai_connection(cfg: AIProviderConfig) -> AITestResponse:
    provider, base_url, api_key, model, _ = _resolve_effective_config(cfg)
    if not base_url:
        return AITestResponse(ok=False, latency_ms=0, message="请先填写 API 地址（Base URL）。", model_used=model)
    if provider != "ollama" and not api_key:
        return AITestResponse(ok=False, latency_ms=0, message="请先填写 API Key。", model_used=model)

    payload = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": '请严格以 JSON 格式回复 {"status":"ok"}'}],
        "max_tokens": 512,
        "temperature": 0,
    }
    if provider == "deepseek":
        payload["reasoning_effort"] = _reasoning_effort_for(cfg)
    t0 = time.perf_counter()
    try:
        resp = await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=20.0, max_retries=1)
        ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code == 200:
            data = resp.json()
            actual_model = data.get("model", model)
            return AITestResponse(
                ok=True,
                latency_ms=ms,
                message=f"连接成功！已启用官方 JSON 输出模式，实测模型：{actual_model}",
                model_used=actual_model,
            )
        return AITestResponse(
            ok=False,
            latency_ms=ms,
            message=f"接口返回 HTTP {resp.status_code}: {resp.text[:200]}",
            model_used=model,
        )
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return AITestResponse(ok=False, latency_ms=ms, message=f"连接失败：{exc}", model_used=model)


async def analyze_drawing_image(
    filename: str,
    image_bytes: bytes,
    content_type: str,
    ai_config: Optional[AIProviderConfig],
) -> ImageAnalyzeResponse:
    """使用统一多模态模型（如 DeepSeek deepseek-flash）直接识别图纸/草图图片并输出严格 JSON 重建 3D。"""
    provider, base_url, api_key, model, _ = _resolve_effective_config(ai_config)

    if api_key or provider == "ollama":
        b64 = base64.b64encode(image_bytes).decode("ascii")
        mime = content_type if content_type and content_type.startswith("image/") else "image/png"

        system_prompt = (
            "你是资深三轴 CNC 机械工艺与 CAD 建模工程师。请仔细识别用户上传的零件工程图或手绘草图，"
            "提取成品精确外尺寸、外形类型（rectangular 矩形 / circular 圆形 / l_shaped L型 / clamp_profile 抱箍 / freeform 任意弯钩异形如机械手夹爪）、"
            "厚度、毛坯尺寸、材料（默认 a3_steel，必须是以下之一：" + _material_catalog_text() + "）及所有钻铣加工特征（顶面、孔、型腔、槽、外轮廓与 R 角）。"
            "如果是歪歪扭扭的异形件（如机械手夹爪、曲柄），请把 part_shape 设为 freeform 并提供按顺时针或逆时针闭合的 outline_points（[[x,y],...]，10~30个关键轮廓点，左下角为(0,0)）。"
            "必须严格输出合法 JSON（遵循 json_object 模式），单位均为 mm：\n"
            "{\n"
            '  "name": "零件名称",\n'
            '  "part_shape": "rectangular|circular|l_shaped|clamp_profile|freeform",\n'
            '  "outline_points": [],\n'
            '  "length_x": 120, "width_y": 80, "thickness_z": 20,\n'
            '  "stock_x": 124, "stock_y": 84, "stock_z": 21.5, "stock_top_allowance": 1.0,\n'
            '  "material_id": "a3_steel",\n'
            '  "features": [\n'
            '    {"id":"f_top","name":"顶面飞面找平","type":"top_face","x":60,"y":40,"length":120,"width":80,"depth":1.0},\n'
            '    {"id":"f_pocket_1","name":"主型腔","type":"pocket","x":60,"y":40,"length":50,"width":30,"depth":8,"corner_radius":4},\n'
            '    {"id":"f_hole_1","name":"通孔 H1","type":"hole","x":16,"y":16,"diameter":8,"depth":20,"through":true,"hole_strategy":"auto"},\n'
            '    {"id":"f_contour","name":"外轮廓精修","type":"contour","x":60,"y":40,"length":120,"width":80,"depth":16,"corner_radius":3}\n'
            "  ],\n"
            '  "confidence_notes": ["已准确读取标注..."],\n'
            '  "items_to_verify": ["请人工核对总厚度与孔位坐标"]\n'
            "}"
        )

        payload = {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": f"请识别这张图纸/草图（文件名：{filename}），以 JSON 返回精确 3D 尺寸和所有可加工钻铣特征。",
                        },
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                },
            ],
            "max_tokens": 4096,
        }
        if provider == "deepseek":
            payload["reasoning_effort"] = _reasoning_effort_for(ai_config)

        try:
            resp = await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=65.0, max_retries=2)
            if resp.status_code == 200:
                data = resp.json()
                actual_model = data.get("model", model)
                content_text = data["choices"][0]["message"]["content"]
                parsed = _extract_json_block(content_text)

                lx = max(10.0, float(parsed.get("length_x", 120)))
                ly = max(10.0, float(parsed.get("width_y", 80)))
                lz = max(3.0, float(parsed.get("thickness_z", 20)))

                feats: list[FeatureItem] = []
                for idx, raw_f in enumerate(parsed.get("features", []), start=1):
                    if not isinstance(raw_f, dict):
                        continue
                    ftype = raw_f.get("type", "hole")
                    if ftype not in ("top_face", "hole", "pocket", "slot", "contour"):
                        continue
                    feats.append(
                        FeatureItem(
                            id=str(raw_f.get("id") or f"f_ai_{idx}"),
                            name=str(raw_f.get("name") or f"识别特征 {idx}"),
                            type=ftype,
                            x=float(raw_f.get("x", lx / 2.0)),
                            y=float(raw_f.get("y", ly / 2.0)),
                            diameter=float(raw_f["diameter"]) if raw_f.get("diameter") is not None else None,
                            width=float(raw_f["width"]) if raw_f.get("width") is not None else None,
                            length=float(raw_f["length"]) if raw_f.get("length") is not None else None,
                            depth=max(0.5, float(raw_f.get("depth", lz if ftype == "hole" else 8.0))),
                            through=bool(raw_f.get("through", ftype == "hole")),
                            corner_radius=max(0.0, float(raw_f.get("corner_radius", 3.5 if ftype in ("pocket", "slot") else 0.0))),
                            hole_strategy=raw_f.get("hole_strategy", "auto")
                            if raw_f.get("hole_strategy") in ("auto", "peck_drill", "helical_bore")
                            else "auto",
                            notes=str(raw_f.get("notes", "")),
                        )
                    )

                if not feats:
                    feats = [
                        FeatureItem(id="f_top", name="顶面飞面找平", type="top_face", x=lx / 2, y=ly / 2, length=lx, width=ly, depth=1.0),
                        FeatureItem(id="f_contour", name="外轮廓精修", type="contour", x=lx / 2, y=ly / 2, length=lx, width=ly, depth=max(4.0, lz - 4.0), corner_radius=3.0),
                    ]

                raw_shape = parsed.get("part_shape", "rectangular")
                if raw_shape not in ("rectangular", "circular", "l_shaped", "clamp_profile", "freeform"):
                    raw_shape = "rectangular"
                raw_outline = [
                    [float(pt[0]), float(pt[1])]
                    for pt in (parsed.get("outline_points") or [])
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2
                ]
                part = PartModel(
                    id=f"img_{abs(hash(filename)) % 10000}",
                    name=str(parsed.get("name") or f"图纸重建件 ({filename})"),
                    source="image_ai",
                    part_shape=raw_shape,  # type: ignore[arg-type]
                    outline_points=raw_outline,
                    length_x=lx,
                    width_y=ly,
                    thickness_z=lz,
                    stock_x=max(lx, float(parsed.get("stock_x", lx + 4.0))),
                    stock_y=max(ly, float(parsed.get("stock_y", ly + 4.0))),
                    stock_z=max(lz, float(parsed.get("stock_z", lz + 1.5))),
                    stock_top_allowance=max(0.0, float(parsed.get("stock_top_allowance", 1.0))),
                    origin_mode="top_front_left",
                    material_id=parsed.get("material_id", "a3_steel")
                    if parsed.get("material_id") in VALID_MATERIAL_IDS
                    else "a3_steel",
                    dimensions_verified=False,
                    features=feats,
                )
                return ImageAnalyzeResponse(
                    used_live_ai=True,
                    provider_label=f"{provider.upper()} · {actual_model}",
                    part=part,
                    confidence_notes=parsed.get("confidence_notes") or [f"已由 {actual_model} 多模态模型完成图纸解析并重建 3D 参数。"],
                    items_to_verify=parsed.get("items_to_verify") or ["请核对成品长宽高、毛坯厚度与各孔位坐标无误后勾选确认。"],
                )
            fallback = _offline_image_demo_part(filename)
            fallback.confidence_notes.insert(
                0, f"模型 {model} 返回 HTTP {resp.status_code}（{resp.text[:140]}），已切换演示结构供您编辑。"
            )
            return fallback
        except Exception as exc:
            fallback = _offline_image_demo_part(filename)
            fallback.confidence_notes.insert(0, f"真实识图接口调用异常（{exc}），已切换为演示结构供您修改。")
            return fallback

    return _offline_image_demo_part(filename)


def _offline_image_demo_part(filename: str) -> ImageAnalyzeResponse:
    part = PartModel(
        id=f"img_demo_{abs(hash(filename)) % 10000}",
        name=f"图纸识别件（{filename.rsplit('.', 1)[0]}）",
        source="image_ai",
        length_x=130.0,
        width_y=85.0,
        thickness_z=18.0,
        stock_x=135.0,
        stock_y=90.0,
        stock_z=20.0,
        stock_top_allowance=1.0,
        origin_mode="top_front_left",
        material_id="a3_steel",
        dimensions_verified=False,
        features=[
            FeatureItem(id="f_top", name="顶面飞面找平", type="top_face", x=65.0, y=42.5, length=130.0, width=85.0, depth=1.0),
            FeatureItem(
                id="f_pocket_img",
                name="主安装型腔（待核对 R 角）",
                type="pocket",
                x=65.0,
                y=42.5,
                length=62.0,
                width=40.0,
                depth=9.0,
                corner_radius=2.5,
                notes="图纸识别内 R 角 2.5mm，建议选中后让 AI 审查当前刀库是否能清根",
            ),
            FeatureItem(id="f_hole_c", name="中心大孔 Ø16（建议螺旋镗孔）", type="hole", x=65.0, y=42.5, diameter=16.0, depth=18.0, through=True, hole_strategy="auto"),
            FeatureItem(id="f_hole_a", name="固定孔 A (Ø8)", type="hole", x=18.0, y=18.0, diameter=8.0, depth=18.0, through=True),
            FeatureItem(id="f_hole_b", name="固定孔 B (Ø8)", type="hole", x=112.0, y=18.0, diameter=8.0, depth=18.0, through=True),
            FeatureItem(id="f_hole_d", name="固定孔 C (Ø8)", type="hole", x=18.0, y=67.0, diameter=8.0, depth=18.0, through=True),
            FeatureItem(id="f_hole_e", name="固定孔 D (Ø8)", type="hole", x=112.0, y=67.0, diameter=8.0, depth=18.0, through=True),
            FeatureItem(id="f_contour", name="外轮廓四周精修", type="contour", x=65.0, y=42.5, length=130.0, width=85.0, depth=14.0, corner_radius=4.0),
        ],
    )
    return ImageAnalyzeResponse(
        used_live_ai=False,
        provider_label="离线演示识图（未配置 API Key）",
        part=part,
        confidence_notes=[
            "当前未检测到有效 API Key，已生成高精度演示重建模型供您体验全流程。",
            "已自动初始化毛坯 135×90×20mm，成品 130×85×18mm，顶面留 1.0mm 飞面余量。",
        ],
        items_to_verify=[
            "请核对工件总厚度（18mm）与毛坯厚度（20mm）是否与您的实物一致。",
            "请重点核对主型腔内圆角 R2.5 是否允许放大至 R3.5（可减少一次手动换刀）。",
        ],
    )


async def review_and_modify_features(
    part: PartModel,
    selected_feature_ids: list[str],
    user_prompt: str,
    mode: str,
    machine: MachineProfile,
    material: MaterialPreset,
    tools: list[ToolItem],
    ai_config: Optional[AIProviderConfig],
    selected_geom_refs: Optional[list[SelectedGeomRef]] = None,
    chat_history: Optional[list[AIChatTurn]] = None,
    recent_actions: Optional[list[str]] = None,
    current_overrides: Optional[list[OperationOverride]] = None,
    current_operations: Optional[list[dict]] = None,
) -> FeatureReviewResponse:
    """
    针对用户在 3D 画布中选中的单个或多个部位（孔/型腔/槽/外轮廓 + 任意面/边/角），
    优先调用 DeepSeek 等统一多模态模型（支持跨轮对话记忆与近期操作上下文），失败时平滑回退到内置工程规则引擎。
    """
    geom_refs = list(selected_geom_refs or [])
    selected = [f for f in part.features if f.id in selected_feature_ids]
    if not selected and not geom_refs:
        selected = part.features[:1]

    provider, base_url, api_key, model, temperature = _resolve_effective_config(ai_config)
    if api_key or provider == "ollama":
        live = await _call_live_llm_for_features(
            part, selected, geom_refs, user_prompt, mode, machine, material, tools,
            provider, base_url, api_key, model, temperature,
            reasoning_effort=_reasoning_effort_for(ai_config),
            chat_history=chat_history,
            recent_actions=recent_actions,
            current_overrides=current_overrides,
            current_operations=current_operations,
        )
        if live is not None:
            return live

    return _rule_based_review_and_modify(part, selected, geom_refs, user_prompt, mode, machine, material, tools)


async def _call_live_llm_for_features(
    part: PartModel,
    selected: list[FeatureItem],
    geom_refs: list[SelectedGeomRef],
    user_prompt: str,
    mode: str,
    machine: MachineProfile,
    material: MaterialPreset,
    tools: list[ToolItem],
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    temperature: float,
    reasoning_effort: str = "high",
    chat_history: Optional[list[AIChatTurn]] = None,
    recent_actions: Optional[list[str]] = None,
    current_overrides: Optional[list[OperationOverride]] = None,
    current_operations: Optional[list[dict]] = None,
) -> Optional[FeatureReviewResponse]:
    context = {
        "machine": {
            "name": machine.name,
            "category": machine.category,
            "has_atc": machine.has_atc,
            "max_rpm": machine.max_rpm,
            "min_rpm": machine.min_rpm,
            "spindle_kw": machine.spindle_kw,
            "spindle_type": machine.spindle_type,
            "rigidity_factor": machine.rigidity_factor,
            "coolant_mode": machine.coolant_mode,
        },
        "material": _material_std_ctx(material),
        "tools": [
            {
                "t": t.t_number,
                "name": t.name,
                "type": t.type,
                "diameter": t.diameter,
                "flute_length": t.flute_length,
                "stickout": t.stickout,
                "flutes": t.flutes,
                "corner_radius": t.corner_radius,
                "shank_diameter": t.shank_diameter,
                "coating": t.coating,
                "material": t.material,
                "suitable_for_steel": t.suitable_for_steel,
            }
            for t in tools
        ],
        "part_geometry": {
            "part_shape": part.part_shape,
            "length_x": part.length_x,
            "width_y": part.width_y,
            "thickness_z": part.thickness_z,
            "edge_fillet": part.edge_fillet,
            "edge_chamfer": part.edge_chamfer,
            "top_fillet": part.top_fillet,
            "corner_fillets": part.corner_fillets,
            "edge_chamfers": part.edge_chamfers,
            "top_edge_fillets": part.top_edge_fillets,
            "stock_top_allowance": part.stock_top_allowance,
        },
        "selected_features": [f.model_dump() for f in selected],
        "selected_geom_refs": [g.model_dump() for g in geom_refs],
        "recent_actions": (recent_actions or [])[-8:],
        "current_overrides": [o.model_dump() for o in (current_overrides or [])][:30],
        "current_operations": [
            {
                k: o.get(k)
                for k in (
                    "feature_id", "feature_name", "op_type", "op_label", "strategy_desc",
                    "tool_id", "tool_number", "tool_name", "tool_diameter", "flute_length", "stickout", "shank_diameter",
                    "rpm", "spindle_direction", "feed_xy", "feed_z", "feed_finish", "feed_ramp", "ramp_angle_deg",
                    "corner_decel_pct", "step_down", "step_over", "safe_z", "coolant", "coolant_mode", "overshoot_mm",
                    "estimated_seconds", "load_percent", "vc_m_min", "fz_mm", "torque_nm",
                    "drill_mode", "peck_q", "thread_spec", "thread_pitch",
                    "cut_direction_used", "anti_witness_mark", "spring_pass", "use_cutter_comp",
                    "status", "skipped", "skip_reason", "messages",
                )
            }
            for o in (current_operations or [])[:60]
            if isinstance(o, dict)
        ],
    }

    system_prompt = (
        "你是面向 CNC 新手的资深三轴 CAD 建模与 CAM 工艺审查专家（精通三菱 M60/M70 无刀库、FluidNC 桌面机、A3 钢钻铣、螺旋镗孔、局部倒圆角 R、局部倒斜角 C 与选面掏空）。\n"
        "上下文 material 里带该材料的公开标准切削数据（vc_range_text 线速 / fz_range_text 每齿进给 / recommended_flutes 刃数 / recommended_tool 推荐刀）——给切削建议时必须以此为准，并结合 machine.category / spindle_kw / rigidity_factor 修正。\n"
        "用户可能在 3D 视口中选中了：已有特征（selected_features），和/或一个或多个几何面/边/角（selected_geom_refs，kind 为 face / edge / corner）。\n"
        "请结合对话历史与 recent_actions，精准理解“上一步 / 刚才那个 / 再往右移 10mm / 再加深 3mm / 改回之前尺寸”等多轮连续指令。\n"
        "【回复风格强约束】：\n"
        "- `summary` 必须极简直白，严格控制在 28 个汉字以内（例如：“孔径 Ø20→Ø26，位置右移至 X70”），绝不写客套废话。\n"
        "- 当模式为“按要求修改”且无明显加工风险时，`findings` 尽量返回空数组 `[]`；仅在确实存在缺刀/断刀/侧面需翻面等风险时输出 1 条简短 `warn` 或 `error`。\n"
        "patches 支持以下 target_scope：\n"
        "1) target_scope='feature'（修改已有特征）：feature_id 必须是已有特征 ID；合法 field 仅限：diameter, depth, corner_radius, chamfer, top_fillet, length, width, x, y, "
        "hole_strategy(auto/peck_drill/helical_bore), cut_direction(auto/climb/conventional), slot_strategy(auto/trochoidal/linear_ramp), "
        "wall_finish_allowance, floor_finish_allowance, engrave_text, engrave_font_size, through(bool), enabled(bool)。\n"
        "   - 若选了孔口边（edge_hole_xxx）且要求「倒圆角/圆润/R角」，请设 field='top_fillet'；若要求「45° 倒斜角/去毛刺/C角」，请设 field='chamfer'。\n"
        "   - 若选了孔底边（edge_hole_bottom_xxx）、型腔顶边（edge_pocket_xxx）或凸台顶边（edge_boss_xxx）且带 linked_feature_id，修改倒斜角请用 field='chamfer'，改圆润圆角请用 field='top_fillet'。\n"
        "   - 若选了孔内壁（face_hole_wall_xxx）或盲孔底面（face_hole_bottom_xxx）且带 linked_feature_id，修改孔径/孔深/通孔/坐标/加工方式请用 target_scope='feature'、feature_id=linked_feature_id 改 diameter/depth/through/x/y/hole_strategy（注意：若改深度小于 thickness_z 则同步 through=false；若打通则 through=true, depth=thickness_z）。\n"
        "   - 若选了型腔内角（corner_pocket_xxx）或型腔内壁/底面（face_pocket_wall_xxx / face_pocket_xxx）且带 linked_feature_id，修改内 R 角/长宽深/精修余量请用 target_scope='feature'、feature_id=linked_feature_id 改 corner_radius/length/width/depth/wall_finish_allowance。\n"
        "   - 若选了凸台顶面/侧面（face_boss_xxx / face_boss_wall_xxx），修改凸台尺寸与高度请用 target_scope='feature' 改 diameter/length/width/depth。\n"
        "2) target_scope='part'（修改零件本体尺寸/局部倒圆角/局部倒斜角）：feature_id 固定为 '__part__'；合法 field 仅限：\n"
        "   - corner_fillets: 字典 {\"fl\":r1,\"fr\":r2,\"br\":r3,\"bl\":r4}，用于对选中的竖直外棱边/外角(corner_fl/corner_fr/corner_br/corner_bl)倒竖向 R 圆角！未选中的角保留原值；若用户选中了某个侧面(face_left/right/front/back)并要求给该侧竖边倒 R 圆角，则把该侧相邻的两个竖角(如 face_left→fl,bl)设为对应 R 值！\n"
        "   - top_edge_fillets: 字典 {\"top_front\":r1,\"top_back\":r2,\"top_left\":r3,\"top_right\":r4}，用于对顶面水平边(edge_top_*)倒**圆润的弧形顶边圆角 R**（用球头刀 3D 分层铣出弧面）！\n"
        "   - top_fillet: 全体顶面外边统一圆润 R 圆角（球头刀 3D 弧面，适合想要圆润顺滑顶边时使用；圆形零件也用此字段）。\n"
        "   - edge_chamfers: 字典 {\"top_front\":c1,\"top_back\":c2,\"top_left\":c3,\"top_right\":c4}，用于仅对选中的顶面边(edge_top_*)倒 **45° 直面斜角 C**（T08 90°倒角刀去毛刺）。\n"
        "   - edge_fillet(全体竖直四角 R), edge_chamfer(全体顶边 45° C), length_x, width_y, thickness_z, stock_top_allowance。\n"
        "3) target_scope='add_feature'（在选中的面上新增孔/型腔/直槽/凸台/刻字）：feature_id 固定为 '__new__'，field 固定为 'feature'，new_value 为完整特征对象：\n"
        "   {\"id\":\"f_ai_new_1\",\"name\":\"...\",\"type\":\"hole|pocket|slot|boss|engrave_text\",\"x\":50,\"y\":40,\"diameter\":12,\"length\":null,\"width\":null,\"depth\":10,\"through\":false,\"corner_radius\":4,\"hole_strategy\":\"auto\",\"enabled\":true,\"notes\":\"...\"}\n"
        "   - 注意：如果选中的是型腔底面（position[2] < 0，例如 Z=-8），在其上向下掏空 6mm 时，depth 必须填绝对深度 8+6=14（若打通则 through=true, depth=thickness_z）！\n"
        "   - 注意：如果选中的是侧面（face_front/back/left/right）要求改宽/改长/加厚，请用 target_scope='part' 修改 length_x/width_y/thickness_z；若要求在侧面打孔，需在 findings 里友好提醒三轴 CNC 加工侧面孔需要翻面装夹（OP2）。\n"
        "4) target_scope='delete_feature'（删掉/撤掉所选孔/槽/凸台/刻字，禁止删除 top_face）：feature_id 填写要删除的特征 ID，field 固定为 'delete'。\n"
        "4.5) target_scope='override'（只改加工工艺参数，不改几何）：feature_id 必须是已有特征 ID；合法 field 仅限：rpm, feed_xy, feed_z, feed_finish, feed_ramp, max_feed_xy, ramp_angle_deg, step_down, step_over, hole_strategy, cut_direction, slot_strategy, anti_witness_mark, spring_pass, use_cutter_comp, spindle_direction, coolant, corner_decel_pct, overshoot_mm, tool_id。\n"
        "   - 用户说「进给改慢 / 转速 1200 / 每层吃刀 0.5 / 步距 2 / 顺铣还是逆铣 / 加弹簧光刀 / 开刀补 / 改冷却 / 换把刀 / 精修进给更慢 / 拐角减速更明显 / 通槽两端延伸 4mm」等工艺参数改动，一律用 target_scope='override'，new_value 填最终值（例如 rpm: 1200、feed_xy: 180、feed_finish: 120、corner_decel_pct: 45、overshoot_mm: 4）。当前生效数值见 context.current_operations，不要乱改用户没提的其它参数。\n"
        "   - 用户点名要用哪把刀时：field='tool_id'，new_value 必须填 context.tools/current_operations 里真实存在的刀具 id（例如 t5_em4），不要编造；如果用户只说「Ø4 立铣刀」这类，从 tools 里找直径和类型最匹配的 enabled 刀并填它的 id。\n"
        "   - overshoot_mm 只对贯通槽 slot 有效，单位为 mm（0~50，默认=刀半径+2mm）；用户说「两端多延伸/少延伸/超程 XX」就改它。\n"
        "   - 这些字段只影响该特征的 OperationOverride；不要用 target_scope='feature' 去改 rpm/feed_xy 这些不存在的几何字段。若用户说「恢复默认」，new_value 可填 null。\n"
        "   - 如果用户只说改参数但没选/指名是哪个特征，先看 selected_features；仍无法确定时不要在 patches 里瞎猜，直接在 summary 用一句问句向用户确认。\n"
        "5) 撤销/重做控制：若用户要求撤销上一步/撤回两步/回到之前操作，请在 JSON 顶层填写 `\"undo_steps\": 1`（或具体步数 `2`），`patches` 留空；若要求重做刚撤销的操作，填写 `\"redo_steps\": 1`。\n"
        "必须严格返回合法 JSON 对象（json_object 模式），格式如下：\n"
        "{\n"
        '  "summary": "一句话总结：说明识别到了哪些面/边/角，以及建议或修改了什么",\n'
        '  "undo_steps": 0,\n'
        '  "redo_steps": 0,\n'
        '  "findings": [{"feature_id":"...","feature_name":"...","severity":"ok|warn|error","title":"...","explanation":"通俗原因","recommendation":"具体建议"}],\n'
        '  "patches": [{"target_scope":"feature|part|add_feature|delete_feature|override","feature_id":"...","feature_name":"...","field":"...","field_label":"中文参数名","old_value":0,"new_value":8,"reason":"..."}]\n'
        "}"
    )

    user_msg = (
        f"当前模式：{'审查所选几何与部位' if mode == 'review' else '按要求修改所选面/边/角或部位'}\n"
        f"用户指令：{user_prompt or '请识别我选中的所有面/边/角与特征，检查尺寸、倒角/圆角、刀具与加工工艺并给出优化补丁。'}\n"
        f"工况上下文 JSON：\n{json.dumps(context, ensure_ascii=False)}"
    )

    payload = {
        "model": model,
        "temperature": temperature,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            *_build_history_messages(chat_history, limit=20),
            {"role": "user", "content": user_msg},
        ],
        "max_tokens": 4096,
    }
    if provider == "deepseek":
        payload["reasoning_effort"] = reasoning_effort

    allowed_feature_fields = {
        "diameter",
        "depth",
        "corner_radius",
        "chamfer",
        "top_fillet",
        "length",
        "width",
        "x",
        "y",
        "hole_strategy",
        "cut_direction",
        "slot_strategy",
        "wall_finish_allowance",
        "floor_finish_allowance",
        "engrave_text",
        "engrave_font_size",
        "through",
        "enabled",
        "anti_witness_mark",
        "spring_pass",
        "use_cutter_comp",
        "thread_spec",
        "boss_shape",
        "engrave_mode",
    }
    allowed_part_fields = {
        "length_x",
        "width_y",
        "thickness_z",
        "edge_fillet",
        "edge_chamfer",
        "top_fillet",
        "corner_fillets",
        "edge_chamfers",
        "top_edge_fillets",
        "stock_top_allowance",
    }
    allowed_override_fields = {
        "tool_id", "rpm", "feed_xy", "feed_z", "feed_finish", "step_down", "step_over",
        "hole_strategy", "cut_direction", "slot_strategy", "anti_witness_mark",
        "spring_pass", "use_cutter_comp", "spindle_direction", "coolant", "corner_decel_pct",
        "overshoot_mm", "feed_ramp", "max_feed_xy", "ramp_angle_deg",
    }
    tool_ids = {t.id for t in tools}
    valid_ids = {f.id for f in part.features}
    fallback_fid = selected[0].id if selected else (geom_refs[0].id if geom_refs else "__part__")
    fallback_fname = selected[0].name if selected else (geom_refs[0].label if geom_refs else part.name)

    try:
        resp = await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=60.0, max_retries=2)
        if resp.status_code != 200:
            return None
        data = resp.json()
        actual_model = data.get("model", model)
        content_text = data["choices"][0]["message"]["content"]
        parsed = _extract_json_block(content_text)

        findings: list[FeatureReviewFinding] = []
        for item in parsed.get("findings", []):
            if not isinstance(item, dict):
                continue
            sev = item.get("severity", "ok")
            if sev not in ("ok", "warn", "error"):
                sev = "ok"
            findings.append(
                FeatureReviewFinding(
                    feature_id=str(item.get("feature_id", fallback_fid)),
                    feature_name=str(item.get("feature_name", fallback_fname)),
                    severity=sev,
                    title=str(item.get("title", "工艺检查")),
                    explanation=str(item.get("explanation", "")),
                    recommendation=str(item.get("recommendation", "")),
                )
            )

        patches: list[FeaturePatch] = []
        for idx, item in enumerate(parsed.get("patches", []), start=1):
            if not isinstance(item, dict):
                continue
            scope = str(item.get("target_scope", "feature"))
            fid = str(item.get("feature_id", ""))
            field = str(item.get("field", ""))
            if scope == "part" and field in allowed_part_fields:
                patches.append(
                    FeaturePatch(
                        target_scope="part",
                        feature_id="__part__",
                        feature_name=str(item.get("feature_name") or "零件几何"),
                        field=field,
                        field_label=str(item.get("field_label", field)),
                        old_value=item.get("old_value"),
                        new_value=item.get("new_value"),
                        reason=str(item.get("reason", "")),
                    )
                )
            elif scope == "add_feature" and isinstance(item.get("new_value"), dict):
                raw_nf = dict(item["new_value"])
                raw_nf.setdefault("id", f"f_ai_geom_{int(time.time()) % 10000}_{idx}")
                raw_nf.setdefault("name", "AI 新增特征")
                if raw_nf.get("type") in ("hole", "pocket", "slot", "boss", "engrave_text"):
                    try:
                        validated_feat = FeatureItem(**raw_nf)
                        patches.append(
                            FeaturePatch(
                                target_scope="add_feature",
                                feature_id=validated_feat.id,
                                feature_name=validated_feat.name,
                                field="feature",
                                field_label=str(item.get("field_label") or "新增特征"),
                                old_value="无",
                                new_value=validated_feat.model_dump(),
                                reason=str(item.get("reason", "按所选面指令新增特征")),
                            )
                        )
                    except Exception:
                        pass
            elif scope == "delete_feature" and fid in valid_ids:
                target_f = next((f for f in part.features if f.id == fid), None)
                if target_f and target_f.type != "top_face":
                    patches.append(
                        FeaturePatch(
                            target_scope="delete_feature",
                            feature_id=fid,
                            feature_name=str(item.get("feature_name") or target_f.name),
                            field="delete",
                            field_label="删除特征",
                            old_value=target_f.name,
                            new_value="已移除",
                            reason=str(item.get("reason") or f"按指令删除 {target_f.name}"),
                        )
                    )
            elif scope == "feature" and fid in valid_ids and field in allowed_feature_fields:
                patches.append(
                    FeaturePatch(
                        target_scope="feature",
                        feature_id=fid,
                        feature_name=str(item.get("feature_name", "")),
                        field=field,
                        field_label=str(item.get("field_label", field)),
                        old_value=item.get("old_value"),
                        new_value=item.get("new_value"),
                        reason=str(item.get("reason", "")),
                    )
                )
            elif scope == "override" and fid in valid_ids and field in allowed_override_fields:
                # 工艺参数覆盖层（OperationOverride）：改转速/进给/切深/步距/刀路策略等，不动几何
                val = item.get("new_value")
                ok = True
                try:
                    if field in ("rpm", "feed_xy", "feed_z", "feed_finish", "feed_ramp", "max_feed_xy"):
                        val = int(round(float(val)))
                        ok = val > 0
                    elif field == "ramp_angle_deg":
                        val = round(float(val), 1)
                        ok = 0.5 <= val <= 45.0
                    elif field == "corner_decel_pct":
                        val = int(round(float(val)))
                        ok = 45 <= val <= 100
                    elif field == "overshoot_mm":
                        val = round(float(val), 2)
                        ok = 0 <= val <= 50
                    elif field in ("step_down", "step_over"):
                        val = round(float(val), 2)
                        ok = val >= 0
                    elif field in ("anti_witness_mark", "spring_pass", "use_cutter_comp", "coolant"):
                        if isinstance(val, str):
                            val = val.strip().lower() in ("true", "1", "yes", "on", "开", "是")
                        else:
                            val = bool(val)
                    elif field == "hole_strategy":
                        ok = val in ("auto", "peck_drill", "helical_bore")
                    elif field == "cut_direction":
                        ok = val in ("auto", "climb", "conventional")
                    elif field == "slot_strategy":
                        ok = val in ("auto", "trochoidal", "linear_ramp")
                    elif field == "spindle_direction":
                        ok = val in ("M03", "M04")
                    elif field == "tool_id":
                        ok = str(val) in tool_ids
                except (TypeError, ValueError):
                    ok = False
                if ok:
                    patches.append(
                        FeaturePatch(
                            target_scope="override",
                            feature_id=fid,
                            feature_name=str(item.get("feature_name", "")),
                            field=field,
                            field_label=str(item.get("field_label", field)),
                            old_value=item.get("old_value"),
                            new_value=val,
                            reason=str(item.get("reason", "")),
                        )
                    )

        undo_steps = max(0, min(10, int(parsed.get("undo_steps") or 0)))
        redo_steps = max(0, min(10, int(parsed.get("redo_steps") or 0)))

        return FeatureReviewResponse(
            used_live_ai=True,
            provider_label=f"{provider.upper()} · {actual_model}",
            summary=str(parsed.get("summary", "已完成所选面/边/角与部位的 AI 识别和审查。")),
            findings=findings,
            patches=patches,
            undo_steps=undo_steps,
            redo_steps=redo_steps,
        )
    except Exception:
        return None


def _rule_based_review_and_modify(
    part: PartModel,
    selected: list[FeatureItem],
    geom_refs: list[SelectedGeomRef],
    user_prompt: str,
    mode: str,
    machine: MachineProfile,
    material: MaterialPreset,
    tools: list[ToolItem],
) -> FeatureReviewResponse:
    findings: list[FeatureReviewFinding] = []
    patches: list[FeaturePatch] = []
    prompt = user_prompt.strip()

    dia_m = re.search(r"(?:直径|孔径|孔|Ø|ø|D|d)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    depth_m = re.search(r"(?:深度|深|切深|扎深)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    r_m = re.search(r"(?:R角|r角|内圆角|外圆角|倒圆角|圆角|R|r)\s*(?:改成|改为|设为|调成|倒|=|到)?\s*[Rr]?\s*(\d+(?:\.\d+)?)", prompt)
    c_m = re.search(r"(?:倒斜角|斜角|倒角|去毛刺|C|c)\s*(?:改成|改为|设为|调成|倒|=|到)?\s*[Cc]?\s*(\d+(?:\.\d+)?)", prompt)
    thick_m = re.search(r"(?:厚度|加厚|减薄|厚)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    len_m = re.search(r"(?:长度|加长|拉长|X方向|长)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    wid_m = re.search(r"(?:宽度|加宽|拉宽|Y方向|宽)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    allow_m = re.search(r"(?:余量)\s*(?:改成|改为|设为|调成|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    want_clear = any(k in prompt for k in ("取消", "清零", "直角", "去掉圆角", "去掉倒角"))
    want_delete = any(k in prompt for k in ("删掉", "删除", "移除", "去掉这个", "撤掉这个", "不要这个")) and not any(
        k in prompt for k in ("去掉圆角", "去掉倒角")
    )
    want_helical = any(k in prompt for k in ("螺旋", "镗孔", "铣孔", "helical"))
    want_drill = any(k in prompt for k in ("啄钻", "麻花钻", "钻孔", "drill")) and not want_helical

    if any(k in prompt for k in ("撤销", "撤回", "回到上一步")) and not any(k in prompt for k in ("但保留", "只撤", "删掉")):
        return FeatureReviewResponse(
            used_live_ai=False,
            provider_label="内置 CNC 工艺引擎",
            summary="已撤销上一步操作",
            findings=[],
            patches=[],
            undo_steps=1,
            redo_steps=0,
        )
    if any(k in prompt for k in ("重做", "恢复撤销")) or prompt.lower() == "redo":
        return FeatureReviewResponse(
            used_live_ai=False,
            provider_label="内置 CNC 工艺引擎",
            summary="已重做上一步操作",
            findings=[],
            patches=[],
            undo_steps=0,
            redo_steps=1,
        )

    # 相对增量偏移解析（如“往右移 10mm / 左移 5 / 上移 6 / 再加深 3mm / 再大 2mm”）
    shift_right_m = re.search(r"(?:往右|向右|右移)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
    shift_left_m = re.search(r"(?:往左|向左|左移)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
    shift_up_m = re.search(r"(?:往上|向上|上移|往后)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
    shift_down_m = re.search(r"(?:往下|向下|下移|往前)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
    delta_depth_m = re.search(r"(?:再加深|加深了?|深增加)\s*(\d+(?:\.\d+)?)", prompt)
    delta_dia_m = re.search(r"(?:再大|加大|放大|扩孔|扩)\s*(\d+(?:\.\d+)?)", prompt)
    shift_dx = (float(shift_right_m.group(1)) if shift_right_m else 0.0) - (float(shift_left_m.group(1)) if shift_left_m else 0.0)
    shift_dy = (float(shift_up_m.group(1)) if shift_up_m else 0.0) - (float(shift_down_m.group(1)) if shift_down_m else 0.0)

    is_modify_intent = (mode == "modify") or bool(
        dia_m or depth_m or r_m or c_m or thick_m or len_m or wid_m or allow_m or want_clear or want_delete or want_helical or want_drill
        or shift_dx != 0.0 or shift_dy != 0.0 or delta_depth_m or delta_dia_m
    )

    # 先处理用户在 3D 中选中的「角 / 边 / 面」(SelectedGeomRef)
    sel_corners = [g for g in geom_refs if g.kind == "corner"]
    sel_edges = [g for g in geom_refs if g.kind == "edge"]
    sel_faces = [g for g in geom_refs if g.kind == "face"]
    pos_x_m = re.search(r"[Xx]\s*(?:移到|改到|改成|改为|设为|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    pos_y_m = re.search(r"[Yy]\s*(?:移到|改到|改成|改为|设为|=|到)?\s*(\d+(?:\.\d+)?)", prompt)
    coord_m = re.search(r"(?:移到|坐标|位置|搬到|放到)\s*[（(]?\s*(\d+(?:\.\d+)?)\s*[,，\s]\s*(\d+(?:\.\d+)?)\s*[）)]?", prompt)
    want_through = any(k in prompt for k in ("通孔", "打穿", "穿透", "贯通"))

    if sel_corners:
        outer_corner_keys = [g.id.replace("corner_", "") for g in sel_corners if g.id in ("corner_fl", "corner_fr", "corner_br", "corner_bl")]
        pocket_corners = [g for g in sel_corners if g.id.startswith("corner_pocket_") and g.linked_feature_id]
        corner_names = "、".join(g.label for g in sel_corners)
        if is_modify_intent and (r_m or want_clear):
            new_r = 0.0 if want_clear and not r_m else min(float(r_m.group(1)), min(part.length_x, part.width_y) * 0.4)
            if outer_corner_keys:
                base_map = {
                    "fl": part.corner_fillets.get("fl", part.edge_fillet),
                    "fr": part.corner_fillets.get("fr", part.edge_fillet),
                    "br": part.corner_fillets.get("br", part.edge_fillet),
                    "bl": part.corner_fillets.get("bl", part.edge_fillet),
                }
                next_map = dict(base_map)
                for ck in outer_corner_keys:
                    if ck in next_map:
                        next_map[ck] = round(new_r, 2)
                patches.append(
                    FeaturePatch(
                        target_scope="part",
                        feature_id="__part__",
                        feature_name=f"所选 {len(outer_corner_keys)} 个外棱角 ({corner_names})",
                        field="corner_fillets",
                        field_label="局部外圆角 R (mm)",
                        old_value=base_map,
                        new_value=next_map,
                        reason=f"仅将选中的「{corner_names}」倒圆角修改为 R{new_r:g}mm，其余未选角保持不变。",
                    )
                )
            seen_pk_ids: set[str] = set()
            for pc in pocket_corners:
                fid_pk = pc.linked_feature_id or ""
                if fid_pk in seen_pk_ids:
                    continue
                seen_pk_ids.add(fid_pk)
                pk_feat = next((f for f in part.features if f.id == fid_pk), None)
                if pk_feat:
                    patches.append(
                        FeaturePatch(
                            target_scope="feature",
                            feature_id=pk_feat.id,
                            feature_name=pk_feat.name,
                            field="corner_radius",
                            field_label="型腔内圆角 R (mm)",
                            old_value=pk_feat.corner_radius,
                            new_value=round(new_r, 2),
                            reason=f"按选中的内角将 {pk_feat.name} 的内 R 角改为 R{new_r:g}mm。",
                        )
                    )
        findings.append(
            FeatureReviewFinding(
                feature_id=sel_corners[0].id,
                feature_name=corner_names,
                severity="ok",
                title=f"已识别选中 {len(sel_corners)} 个棱角",
                explanation="外轮廓与型腔内部竖直圆角均由立铣刀圆弧插补一次成型；内 R 角越大越不容易振刀断小刀。",
                recommendation="可指定倒 R3~R12 圆角消除尖角应力，或清零恢复 90° 直角。",
            )
        )

    if sel_edges:
        outer_edge_keys = [g.id.replace("edge_", "") for g in sel_edges if g.id.startswith("edge_top_")]
        has_circular_top_edge = any(g.id in ("edge_outer_top_circle", "edge_circular_top") for g in sel_edges)
        linked_edges = [g for g in sel_edges if g.linked_feature_id]
        edge_names = "、".join(g.label for g in sel_edges)
        want_round_top = any(k in prompt for k in ("圆角", "圆润", "弧", "圆边", "R", "r")) and not (c_m or "斜角" in prompt)
        want_chamfer_top = bool(c_m or "斜角" in prompt or "毛刺" in prompt or ("倒角" in prompt and not want_round_top))

        if is_modify_intent and (want_round_top or want_chamfer_top or want_clear):
            if want_clear and not r_m and not c_m:
                if outer_edge_keys:
                    base_tef = {k: part.top_edge_fillets.get(k, part.top_fillet) for k in ("top_front", "top_back", "top_left", "top_right")}
                    next_tef = {**base_tef, **{ek: 0.0 for ek in outer_edge_keys}}
                    base_ec = {k: part.edge_chamfers.get(k, part.edge_chamfer) for k in ("top_front", "top_back", "top_left", "top_right")}
                    next_ec = {**base_ec, **{ek: 0.0 for ek in outer_edge_keys}}
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name=edge_names, field="top_edge_fillets", field_label="顶边圆润 R", old_value=base_tef, new_value=next_tef, reason="取消所选顶边圆角。"))
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name=edge_names, field="edge_chamfers", field_label="顶边斜角 C", old_value=base_ec, new_value=next_ec, reason="取消所选顶边斜角。"))
                elif has_circular_top_edge:
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name="圆形顶边", field="top_fillet", field_label="顶边圆润 R", old_value=part.top_fillet, new_value=0.0, reason="取消圆边倒圆。"))
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name="圆形顶边", field="edge_chamfer", field_label="顶边斜角 C", old_value=part.edge_chamfer, new_value=0.0, reason="取消圆边斜角。"))
                for he in linked_edges:
                    hf = next((f for f in part.features if f.id == (he.linked_feature_id or "")), None)
                    if hf:
                        patches.append(FeaturePatch(target_scope="feature", feature_id=hf.id, feature_name=hf.name, field="chamfer", field_label="倒斜角 C", old_value=hf.chamfer, new_value=0.0, reason="取消斜角。"))
                        patches.append(FeaturePatch(target_scope="feature", feature_id=hf.id, feature_name=hf.name, field="top_fillet", field_label="倒圆角 R", old_value=hf.top_fillet, new_value=0.0, reason="取消圆角。"))
            elif want_round_top:
                new_rf = min(6.0, max(0.4, float(r_m.group(1)) if r_m else 2.5))
                if outer_edge_keys:
                    base_tef = {k: part.top_edge_fillets.get(k, part.top_fillet) for k in ("top_front", "top_back", "top_left", "top_right")}
                    next_tef = {**base_tef, **{ek: round(new_rf, 2) for ek in outer_edge_keys}}
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name=f"所选 {len(outer_edge_keys)} 条顶面边", field="top_edge_fillets", field_label="顶边圆润 R (mm)", old_value=base_tef, new_value=next_tef, reason=f"给「{edge_names}」倒 R{new_rf:g} 圆润圆弧角（T09 球头刀 3D 分层扫掠）。"))
                elif has_circular_top_edge:
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name="圆形外顶边", field="top_fillet", field_label="顶边圆润 R (mm)", old_value=part.top_fillet, new_value=round(new_rf, 2), reason=f"给圆形顶边倒 R{new_rf:g} 圆润圆角。"))
                seen_le_ids: set[str] = set()
                for he in linked_edges:
                    fid_le = he.linked_feature_id or ""
                    if fid_le in seen_le_ids:
                        continue
                    seen_le_ids.add(fid_le)
                    hf = next((f for f in part.features if f.id == fid_le), None)
                    if hf:
                        patches.append(FeaturePatch(target_scope="feature", feature_id=hf.id, feature_name=hf.name, field="top_fillet", field_label="孔口/边圆润 R (mm)", old_value=hf.top_fillet, new_value=round(min(new_rf, (hf.diameter or 20) * 0.35), 2), reason=f"为 {hf.name} 口部倒 R{new_rf:g} 圆润圆角。"))
            else:
                new_c = min(3.5, max(0.2, float(c_m.group(1)) if c_m else 1.0))
                if outer_edge_keys:
                    base_ec = {k: part.edge_chamfers.get(k, part.edge_chamfer) for k in ("top_front", "top_back", "top_left", "top_right")}
                    next_ec = {**base_ec, **{ek: round(new_c, 2) for ek in outer_edge_keys}}
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name=f"所选 {len(outer_edge_keys)} 条顶面边", field="edge_chamfers", field_label="局部顶面倒斜角 C (mm)", old_value=base_ec, new_value=next_ec, reason=f"仅对选中的「{edge_names}」倒 45° 斜角 C{new_c:g}mm，自动联动 T08 90° 倒角刀。"))
                elif has_circular_top_edge:
                    patches.append(FeaturePatch(target_scope="part", feature_id="__part__", feature_name="圆形外顶边", field="edge_chamfer", field_label="顶边倒斜角 C (mm)", old_value=part.edge_chamfer, new_value=round(new_c, 2), reason=f"圆形顶边倒 45° 斜角 C{new_c:g}mm。"))
                seen_le_ids = set()
                for he in linked_edges:
                    fid_le = he.linked_feature_id or ""
                    if fid_le in seen_le_ids:
                        continue
                    seen_le_ids.add(fid_le)
                    hf = next((f for f in part.features if f.id == fid_le), None)
                    if hf:
                        patches.append(FeaturePatch(target_scope="feature", feature_id=hf.id, feature_name=hf.name, field="chamfer", field_label="轮廓/孔口倒斜角 C (mm)", old_value=hf.chamfer, new_value=round(new_c, 2), reason=f"为 {hf.name} 边缘增加 C{new_c:g}mm 45° 去毛刺倒角。"))
        findings.append(
            FeatureReviewFinding(
                feature_id=sel_edges[0].id,
                feature_name=edge_names,
                severity="ok",
                title=f"已识别选中 {len(sel_edges)} 条棱边",
                explanation="三轴 CNC 支持两种顶边加工：① 圆润弧面 R 角（T09 球头刀 3D 分层扫掠或内R成型刀）；② 45° 去毛刺斜角 C（T08 90° 倒角刀侧刃一刀走边）。",
                recommendation="想要圆润手感建议改倒 R2~R3 圆角；仅需去毛刺划手建议用 C0.5~C1.0 斜角。",
            )
        )

    if sel_faces:
        face_names = "、".join(g.label for g in sel_faces)
        has_side = any(g.id in ("face_front", "face_back", "face_left", "face_right") for g in sel_faces)
        linked_face_feats: list[FeatureItem] = []
        seen_lff: set[str] = set()
        for gf in sel_faces:
            if gf.linked_feature_id and gf.linked_feature_id not in seen_lff:
                lf = next((f for f in part.features if f.id == gf.linked_feature_id), None)
                if lf:
                    seen_lff.add(lf.id)
                    linked_face_feats.append(lf)

        if is_modify_intent:
            # 1) 若选中的是孔内壁/盲孔底/型腔壁/型腔底/凸台面且指令是在修改该特征参数，直接改该特征（并自动联动 2D 草图）
            for lf in linked_face_feats:
                if coord_m:
                    nx, ny = float(coord_m.group(1)), float(coord_m.group(2))
                    if nx != lf.x:
                        patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="x", field_label="X 坐标 (mm)", old_value=lf.x, new_value=nx, reason=f"整体移动 {lf.name} 至 X={nx:g}mm。"))
                    if ny != lf.y:
                        patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="y", field_label="Y 坐标 (mm)", old_value=lf.y, new_value=ny, reason=f"整体移动 {lf.name} 至 Y={ny:g}mm。"))
                else:
                    if pos_x_m:
                        nx = float(pos_x_m.group(1))
                        if nx != lf.x:
                            patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="x", field_label="X 坐标 (mm)", old_value=lf.x, new_value=nx, reason=f"整体移动 {lf.name} 至 X={nx:g}mm。"))
                    if pos_y_m:
                        ny = float(pos_y_m.group(1))
                        if ny != lf.y:
                            patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="y", field_label="Y 坐标 (mm)", old_value=lf.y, new_value=ny, reason=f"整体移动 {lf.name} 至 Y={ny:g}mm。"))

                if dia_m and lf.type in ("hole", "boss") and not ("加" in prompt or "打" in prompt or "掏" in prompt):
                    nd = float(dia_m.group(1))
                    if nd != lf.diameter:
                        patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="diameter", field_label="直径 Ø (mm)", old_value=lf.diameter, new_value=nd, reason=f"修改 {lf.name} 直径为 Ø{nd:g}mm。"))
                if want_through and lf.type == "hole":
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="depth", field_label="加工深度 (mm)", old_value=lf.depth, new_value=part.thickness_z, reason=f"将 {lf.name} 打穿为通孔（深 {part.thickness_z:g}mm）。"))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="through", field_label="通孔", old_value=lf.through, new_value=True, reason="设为通孔。"))
                elif depth_m and not ("加" in prompt or "打" in prompt or "掏" in prompt):
                    ndep = min(part.thickness_z, max(0.5, float(depth_m.group(1))))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="depth", field_label="加工深度 (mm)", old_value=lf.depth, new_value=ndep, reason=f"修改 {lf.name} 深度为 {ndep:g}mm。"))
                    if lf.type == "hole" and ndep < part.thickness_z - 0.3 and lf.through:
                        patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="through", field_label="通孔", old_value=lf.through, new_value=False, reason="深度小于板厚，转为盲孔。"))
                if want_helical and lf.type == "hole" and lf.hole_strategy != "helical_bore":
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="hole_strategy", field_label="孔加工方式", old_value=lf.hole_strategy, new_value="helical_bore", reason="改用螺旋镗孔，圆度更高且少换刀。"))
                if r_m and lf.type in ("hole", "pocket", "slot", "boss") and not ("内" in prompt):
                    nrf = min(4.0, max(0.3, float(r_m.group(1))))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="top_fillet", field_label="顶口圆润倒圆 R (mm)", old_value=lf.top_fillet, new_value=nrf, reason=f"给 {lf.name} 顶口倒 R{nrf:g} 圆润圆角。"))
                elif (c_m or "斜角" in prompt or "毛刺" in prompt) and lf.type in ("hole", "pocket", "slot", "boss"):
                    ncf = min(3.5, max(0.2, float(c_m.group(1)) if c_m else 1.0))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="chamfer", field_label="顶口倒斜角 C (mm)", old_value=lf.chamfer, new_value=ncf, reason=f"给 {lf.name} 顶口倒 C{ncf:g} 45° 斜角。"))
                if allow_m and lf.type in ("pocket", "slot"):
                    nal = float(allow_m.group(1))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="wall_finish_allowance", field_label="侧壁精修余量 (mm)", old_value=lf.wall_finish_allowance, new_value=nal, reason=f"调整 {lf.name} 侧壁精修余量为 {nal:g}mm。"))
                if len_m and lf.type in ("pocket", "slot", "boss"):
                    nl = max(4.0, float(len_m.group(1)))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="length", field_label="长度 (mm)", old_value=lf.length, new_value=nl, reason=f"调整 {lf.name} 长度为 {nl:g}mm。"))
                if wid_m and lf.type in ("pocket", "slot", "boss"):
                    nw = max(4.0, float(wid_m.group(1)))
                    patches.append(FeaturePatch(feature_id=lf.id, feature_name=lf.name, field="width", field_label="宽度 (mm)", old_value=lf.width, new_value=nw, reason=f"调整 {lf.name} 宽度为 {nw:g}mm。"))

            # 2) 若选中的是零件外表面（未绑定局部特征），直接修改零件外形尺寸或飞面余量
            if not linked_face_feats:
                if thick_m:
                    nv = max(3.0, float(thick_m.group(1)))
                    patches.append(
                        FeaturePatch(
                            target_scope="part",
                            feature_id="__part__",
                            feature_name=face_names,
                            field="thickness_z",
                            field_label="零件厚度 Z (mm)",
                            old_value=part.thickness_z,
                            new_value=nv,
                            reason=f"按指令将零件厚度调整为 {nv:g}mm。",
                        )
                    )
                if len_m:
                    nv = max(10.0, float(len_m.group(1)))
                    patches.append(
                        FeaturePatch(
                            target_scope="part",
                            feature_id="__part__",
                            feature_name=face_names,
                            field="length_x",
                            field_label="零件长度 X (mm)",
                            old_value=part.length_x,
                            new_value=nv,
                            reason=f"按指令将零件长度调整为 {nv:g}mm。",
                        )
                    )
                if wid_m:
                    nv = max(10.0, float(wid_m.group(1)))
                    patches.append(
                        FeaturePatch(
                            target_scope="part",
                            feature_id="__part__",
                            feature_name=face_names,
                            field="width_y",
                            field_label="零件宽度 Y (mm)",
                            old_value=part.width_y,
                            new_value=nv,
                            reason=f"按指令将零件宽度调整为 {nv:g}mm。",
                        )
                    )
            if allow_m and any(g.id == "face_top" for g in sel_faces):
                nv = max(0.0, min(5.0, float(allow_m.group(1))))
                patches.append(
                    FeaturePatch(
                        target_scope="part",
                        feature_id="__part__",
                        feature_name="顶面 (Z=0)",
                        field="stock_top_allowance",
                        field_label="顶面飞面余量 (mm)",
                        old_value=part.stock_top_allowance,
                        new_value=nv,
                        reason=f"将顶面飞面找平余量调整为 {nv:g}mm。",
                    )
                )
            # 在选中的顶面/型腔底面/凸台顶面快速加孔
            if ("加" in prompt or "掏" in prompt or "打" in prompt) and ("孔" in prompt) and dia_m:
                f0 = sel_faces[0]
                cx = f0.position[0] if len(f0.position) >= 2 else part.length_x / 2.0
                cy = f0.position[1] if len(f0.position) >= 2 else part.width_y / 2.0
                z_drop = abs(f0.position[2]) if len(f0.position) >= 3 and f0.position[2] < 0 else 0.0
                d_val = float(dia_m.group(1))
                is_th = "通孔" in prompt or "穿透" in prompt or "打穿" in prompt
                raw_dep = float(depth_m.group(1)) if depth_m else (part.thickness_z if is_th else 10.0)
                abs_dep = part.thickness_z if is_th else min(part.thickness_z, z_drop + raw_dep)
                nf = FeatureItem(
                    id=f"f_face_h_{int(time.time()) % 10000}",
                    name=f"{f0.label.split(' ')[0]} Ø{d_val:g}×{abs_dep:g}",
                    type="hole",
                    x=round(cx, 2),
                    y=round(cy, 2),
                    diameter=d_val,
                    depth=round(abs_dep, 2),
                    through=is_th or abs_dep >= part.thickness_z - 0.2,
                    hole_strategy="helical_bore" if d_val > 12 else "auto",
                    notes=f"由 AI 根据所选面「{f0.label}」生成",
                )
                patches.append(
                    FeaturePatch(
                        target_scope="add_feature",
                        feature_id=nf.id,
                        feature_name=nf.name,
                        field="feature",
                        field_label="在所选面新增孔特征",
                        old_value="无",
                        new_value=nf.model_dump(),
                        reason=f"在「{f0.label}」中心新增 Ø{d_val:g} 深 {abs_dep:g}mm 孔。",
                    )
                )
        findings.append(
            FeatureReviewFinding(
                feature_id=sel_faces[0].id,
                feature_name=face_names,
                severity="warn" if has_side else "ok",
                title=f"已识别选中 {len(sel_faces)} 个面" + ("（含侧面）" if has_side else ""),
                explanation=(
                    "三轴 CNC 主轴沿 Z 轴向下加工：顶面与型腔底面可直接一次性钻铣掏空；若需在侧面钻孔/开槽，需在第二序翻面立夹。"
                    if has_side
                    else "所选水平面可直接三轴钻铣或在此面新建 2D 草图进行拉伸掏空/建凸台。"
                ),
                recommendation="可直接在下方输入修改尺寸/加孔指令，或点击「在此面新建 2D 草图」手动绘制掏空。",
            )
        )

    end_mills = [t for t in tools if t.type == "end_mill" and t.suitable_for_steel]
    drills = [t for t in tools if t.type == "drill" and t.suitable_for_steel]
    smallest_em = min(end_mills, key=lambda t: t.diameter) if end_mills else None

    for feat in selected:
        if is_modify_intent:
            if want_delete and feat.type != "top_face":
                patches.append(
                    FeaturePatch(
                        target_scope="delete_feature",
                        feature_id=feat.id,
                        feature_name=feat.name,
                        field="delete",
                        field_label="删除特征",
                        old_value=feat.name,
                        new_value="已移除",
                        reason=f"按指令删除 {feat.name}。",
                    )
                )
                continue
            if shift_dx != 0.0:
                nx = round(max(4.0, min(part.length_x - 4.0, feat.x + shift_dx)), 2)
                if nx != feat.x:
                    patches.append(FeaturePatch(feature_id=feat.id, feature_name=feat.name, field="x", field_label="X 坐标 (mm)", old_value=feat.x, new_value=nx, reason=f"X 坐标{'右' if shift_dx > 0 else '左'}移至 {nx:g}mm。"))
            if shift_dy != 0.0:
                ny = round(max(4.0, min(part.width_y - 4.0, feat.y + shift_dy)), 2)
                if ny != feat.y:
                    patches.append(FeaturePatch(feature_id=feat.id, feature_name=feat.name, field="y", field_label="Y 坐标 (mm)", old_value=feat.y, new_value=ny, reason=f"Y 坐标{'上' if shift_dy > 0 else '下'}移至 {ny:g}mm。"))
            if delta_dia_m and feat.type in ("hole", "boss") and not dia_m:
                new_d = round((feat.diameter or 10.0) + float(delta_dia_m.group(1)), 2)
                patches.append(FeaturePatch(feature_id=feat.id, feature_name=feat.name, field="diameter", field_label="孔径 Ø (mm)", old_value=feat.diameter, new_value=new_d, reason=f"孔径增加至 Ø{new_d:g}mm。"))
            if delta_depth_m and not depth_m:
                new_dep = round(min(part.thickness_z, feat.depth + float(delta_depth_m.group(1))), 2)
                if new_dep != feat.depth:
                    patches.append(FeaturePatch(feature_id=feat.id, feature_name=feat.name, field="depth", field_label="加工深度 (mm)", old_value=feat.depth, new_value=new_dep, reason=f"深度增加至 {new_dep:g}mm。"))
            if dia_m and feat.type == "hole":
                new_d = float(dia_m.group(1))
                if new_d != feat.diameter:
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="diameter",
                            field_label="孔径 Ø (mm)",
                            old_value=feat.diameter,
                            new_value=new_d,
                            reason=f"按指令将 {feat.name} 孔径修改为 Ø{new_d:g}mm。",
                        )
                    )
            if depth_m:
                new_dep = float(depth_m.group(1))
                if new_dep != feat.depth:
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="depth",
                            field_label="加工深度 (mm)",
                            old_value=feat.depth,
                            new_value=new_dep,
                            reason=f"按指令将 {feat.name} 深度调整为 {new_dep:g}mm。",
                        )
                    )
            if r_m and feat.type in ("pocket", "slot", "contour"):
                new_r = float(r_m.group(1))
                if new_r != feat.corner_radius:
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="corner_radius",
                            field_label="内/外 R 角 (mm)",
                            old_value=feat.corner_radius,
                            new_value=new_r,
                            reason=f"将 {feat.name} 的 R 角调整为 R{new_r:g}。",
                        )
                    )
            if feat.type in ("hole", "boss"):
                if r_m or (any(k in prompt for k in ("圆角", "圆润", "弧")) and not (c_m or "斜角" in prompt)):
                    nrf = min(4.0, max(0.3, float(r_m.group(1)) if r_m else 1.5))
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="top_fillet",
                            field_label="顶口圆润 R (mm)",
                            old_value=feat.top_fillet,
                            new_value=nrf,
                            reason=f"给 {feat.name} 顶口倒 R{nrf:g} 圆润圆角。",
                        )
                    )
                elif c_m or "斜角" in prompt or "倒角" in prompt or "毛刺" in prompt:
                    ncf = min(3.5, max(0.2, float(c_m.group(1)) if c_m else 1.0))
                    patches.append(
                        FeaturePatch(
                            feature_id=feat.id,
                            feature_name=feat.name,
                            field="chamfer",
                            field_label="顶口倒斜角 C (mm)",
                            old_value=feat.chamfer,
                            new_value=ncf,
                            reason=f"给 {feat.name} 顶口倒 C{ncf:g} 45° 斜角。",
                        )
                    )
            if allow_m and feat.type in ("pocket", "slot", "contour"):
                new_al = float(allow_m.group(1))
                patches.append(
                    FeaturePatch(
                        feature_id=feat.id,
                        feature_name=feat.name,
                        field="wall_finish_allowance",
                        field_label="侧壁精修余量 (mm)",
                        old_value=feat.wall_finish_allowance,
                        new_value=new_al,
                        reason=f"将精加工余量调整为 {new_al:g}mm。",
                    )
                )
            if want_helical and feat.type == "hole" and feat.hole_strategy != "helical_bore":
                patches.append(
                    FeaturePatch(
                        feature_id=feat.id,
                        feature_name=feat.name,
                        field="hole_strategy",
                        field_label="孔加工方式",
                        old_value=feat.hole_strategy,
                        new_value="helical_bore",
                        reason="改用立铣刀螺旋镗孔，无需单独换钻头且圆度更高。",
                    )
                )
            if want_drill and feat.type == "hole" and feat.hole_strategy != "peck_drill":
                patches.append(
                    FeaturePatch(
                        feature_id=feat.id,
                        feature_name=feat.name,
                        field="hole_strategy",
                        field_label="孔加工方式",
                        old_value=feat.hole_strategy,
                        new_value="peck_drill",
                        reason="切换为麻花钻啄钻排屑模式。",
                    )
                )

        if feat.type == "hole":
            d = feat.diameter or 8.0
            has_drill = any(abs(t.diameter - d) <= 0.15 for t in drills)
            findings.append(
                FeatureReviewFinding(
                    feature_id=feat.id,
                    feature_name=feat.name,
                    severity="warn" if not has_drill else "ok",
                    title=f"无 Ø{d:g} 钻头，推荐螺旋镗孔" if not has_drill else f"Ø{d:g} 孔参数合理",
                    explanation="当前刀库无对应钻头时用立铣刀螺旋镗孔可减少手动换刀并提升圆度。" if not has_drill else "刀库刀具与深度匹配正常。",
                    recommendation="可使用螺旋镗孔或按当前啄钻方案加工。",
                )
            )
        elif feat.type in ("pocket", "slot"):
            r_c = feat.corner_radius
            too_small = smallest_em is not None and r_c > 0 and r_c < smallest_em.diameter / 2.0 + 0.3
            findings.append(
                FeatureReviewFinding(
                    feature_id=feat.id,
                    feature_name=feat.name,
                    severity="warn" if too_small else "ok",
                    title=f"内 R 角 R{r_c:g} 偏小" if too_small else f"型腔深度 {feat.depth:g}mm 与 R{r_c:g} 匹配良好",
                    explanation="建议 R 角 ≥ 3.5mm 以便 Ø6 钢用铣刀顺畅清角并减少换刀。" if too_small else "可采用中心螺旋下刀 + 自适应恒负载开粗。",
                    recommendation="若装配允许可放大内 R 角至 R3.5 或 R4.0。" if too_small else "参数安全，可直接加工。",
                )
            )
        else:
            findings.append(
                FeatureReviewFinding(
                    feature_id=feat.id,
                    feature_name=feat.name,
                    severity="ok",
                    title=f"{feat.name} 检查正常",
                    explanation="特征尺寸与当前机床刚性匹配。",
                    recommendation="可直接生成刀路。",
                )
            )

    all_labels = [g.label for g in geom_refs] + [f.name for f in selected]
    names = "、".join(all_labels[:2]) + (f" 等 {len(all_labels)} 处" if len(all_labels) > 2 else "")
    if is_modify_intent and patches:
        findings = [fd for fd in findings if fd.severity != "ok"]
        short_changes = " · ".join(f"{p.field_label.split(' ')[0]}→{p.new_value}" for p in patches[:2] if not isinstance(p.new_value, dict))
        summary_txt = f"已修改 {names}" + (f"（{short_changes}）" if short_changes else "")
    else:
        summary_txt = f"已识别「{names}」并完成工艺审查。"
    return FeatureReviewResponse(
        used_live_ai=False,
        provider_label="内置 CNC 工艺引擎",
        summary=summary_txt,
        findings=findings,
        patches=patches,
    )


def _infer_regular_polygon_sides(text: str) -> Optional[int]:
    """从特征名称、备注或用户描述中识别正多边形边数（防止 LLM 只写“六角盲腔”却漏掉 polygon_points）。"""
    if not text:
        return None
    low = text.lower()
    if any(k in low for k in ("六角", "六边", "hex", "hexagon")):
        return 6
    if any(k in low for k in ("八角", "八边", "oct", "octagon")):
        return 8
    if any(k in low for k in ("五角", "五边", "pent", "pentagon")):
        return 5
    if any(k in low for k in ("三角", "三边", "triangle")):
        return 3
    m = re.search(r"正?\s*(\d+)\s*(?:边形|角形)", text)
    if m:
        n = int(m.group(1))
        if 3 <= n <= 16:
            return n
    return None


def _build_regular_polygon_points(
    cx: float,
    cy: float,
    radius: float,
    sides: int,
    rotation_deg: float = 0.0,
) -> list[list[float]]:
    """按外接圆半径与边数确定性生成逆时针正多边形顶点 [[x, y], ...]，零三角计算误差。"""
    n = max(3, min(16, int(sides)))
    r = max(1.0, float(radius))
    rot = math.radians(rotation_deg)
    return [
        [
            round(cx + r * math.cos(rot + 2.0 * math.pi * k / n), 2),
            round(cy + r * math.sin(rot + 2.0 * math.pi * k / n), 2),
        ]
        for k in range(n)
    ]


def _sanitize_ai_part(part: PartModel) -> tuple[PartModel, list[str]]:
    """
    AI 建模后置几何与物理一致性核验（确定性几何内核守门员）：
    1. 盲孔 vs 通孔强校验（depth < thickness_z - 0.6 强制 through=False）；
    2. 大孔（> Ø12mm）自动默认 helical_bore；
    3. 多边形/六角形自动合成与顶点同步：凡特征为正多边形但缺少 polygon_points，确定性生成精确 N 边形顶点，并在坐标收敛时同步平移顶点；
    4. 坐标边界、圆角半径与最小壁厚保护 + 自动错开重合的多孔。
    """
    notes: list[str] = []
    holes = [f for f in part.features if f.type == "hole"]

    # 检查大孔是否导致工件过小放不下（例如两个 Ø30 孔至少需要 2*30 + 24 = 84mm 长、30 + 16 = 46mm 宽）
    if holes:
        max_d = max((h.diameter or 8.0) for h in holes)
        min_needed_y = max_d + 16.0
        min_needed_x = max_d + 16.0
        if len(holes) == 2:
            d_sum = sum((h.diameter or 8.0) for h in holes)
            min_needed_x = max(min_needed_x, d_sum + 26.0)
        if part.length_x < min_needed_x:
            part.length_x = round(min_needed_x + 10.0, 1)
            part.stock_x = max(part.stock_x, part.length_x + 4.0)
            notes.append(f"为保证孔间与边缘安全壁厚，已自动将零件长度调整至 {part.length_x:g}mm。")
        if part.width_y < min_needed_y:
            part.width_y = round(min_needed_y + 10.0, 1)
            part.stock_y = max(part.stock_y, part.width_y + 4.0)
            notes.append(f"为保证孔径边缘安全壁厚，已自动将零件宽度调整至 {part.width_y:g}mm。")

    lx, ly, lz = part.length_x, part.width_y, part.thickness_z

    # 修复盲孔/通孔标记、大孔螺旋策略及单孔越界
    for f in part.features:
        if f.type == "hole":
            d = max(1.0, float(f.diameter or 8.0))
            f.diameter = d
            if f.depth >= lz - 0.5:
                f.depth = lz
                f.through = True
            else:
                f.through = False
            if d > 12.5 and f.hole_strategy == "auto":
                f.hole_strategy = "helical_bore"
            margin = d / 2.0 + 4.0
            f.x = round(min(max(f.x, margin), max(margin, lx - margin)), 2)
            f.y = round(min(max(f.y, margin), max(margin, ly - margin)), 2)
        elif f.type in ("pocket", "slot", "boss"):
            inferred_sides = _infer_regular_polygon_sides(f"{f.name} {f.notes}") if f.type in ("pocket", "boss") else None
            base_dim = max(float(f.diameter or 0.0), float(f.length or 0.0), float(f.width or 0.0))
            if inferred_sides and len(f.polygon_points) < 3:
                dia = min(min(lx, ly) - 8.0, max(4.0, base_dim or 20.0))
                f.length = round(dia, 2)
                f.width = round(dia, 2)
                f.corner_radius = 0.0
                f.polygon_points = _build_regular_polygon_points(f.x, f.y, dia / 2.0, inferred_sides)
                if f.type == "boss":
                    f.boss_shape = "polygon"
                notes.append(f"已自动按精确正{inferred_sides}边形几何补全「{f.name}」顶点。")
            if f.type == "boss":
                if len(f.polygon_points) >= 3:
                    f.boss_shape = "polygon"
                f.depth = max(0.5, min(60.0, f.depth))
                f.through = False
            else:
                if f.type == "slot" and f.span_axis in ("x", "y"):
                    # 贯通槽：保持横贯整件的完整几何，绝不做边界内缩/居中夹紧（否则会变回中间短矩形）
                    axis = f.span_axis
                    sw = round(min(max(2.0, float(f.width or 8.0)), max(2.0, (ly if axis == "x" else lx) - 2.0)), 2)
                    f.width = sw
                    f.depth = min(lz, max(0.5, f.depth))
                    f.through = f.depth >= lz - 0.4
                    f.slot_strategy = "linear_ramp"
                    if axis == "x":
                        f.x, f.y = round(lx / 2.0, 2), round(min(max(f.y, sw / 2.0 + 0.1), max(sw / 2.0 + 0.1, ly - sw / 2.0 - 0.1)), 2)
                        f.length = round(lx, 2)
                        stroke = [[0.0, f.y, 0.0], [round(lx, 2), f.y, 0.0]]
                        if len(f.polygon_points) < 3:
                            raw = build_rotated_slot_polygon(lx / 2.0, f.y, lx + sw, sw, 0.0)
                            f.polygon_points = _clip_polygon_to_rect(raw, lx, ly)
                    else:
                        f.x, f.y = round(min(max(f.x, sw / 2.0 + 0.1), max(sw / 2.0 + 0.1, lx - sw / 2.0 - 0.1)), 2), round(ly / 2.0, 2)
                        f.length = round(ly, 2)
                        stroke = [[f.x, 0.0, 0.0], [f.x, round(ly, 2), 0.0]]
                        if len(f.polygon_points) < 3:
                            raw = build_rotated_slot_polygon(f.x, ly / 2.0, ly + sw, sw, 90.0)
                            f.polygon_points = _clip_polygon_to_rect(raw, lx, ly)
                    if not f.engrave_strokes:
                        f.engrave_strokes = [stroke]
                    continue
                pw = min(lx - 8.0, max(4.0, float(f.length or 30.0)))
                ph = min(ly - 8.0, max(4.0, float(f.width or 20.0)))
                f.length = round(pw, 2)
                f.width = round(ph, 2)
                f.depth = min(lz, max(0.5, f.depth))
                f.through = f.depth >= lz - 0.4
                old_x, old_y = f.x, f.y
                f.x = round(min(max(f.x, pw / 2.0 + 3.0), max(pw / 2.0 + 3.0, lx - pw / 2.0 - 3.0)), 2)
                f.y = round(min(max(f.y, ph / 2.0 + 3.0), max(ph / 2.0 + 3.0, ly - ph / 2.0 - 3.0)), 2)
                if len(f.polygon_points) >= 3:
                    dx, dy = f.x - old_x, f.y - old_y
                    if abs(dx) > 1e-4 or abs(dy) > 1e-4:
                        f.polygon_points = [[round(pt[0] + dx, 2), round(pt[1] + dy, 2)] for pt in f.polygon_points]
                else:
                    max_r = min(pw, ph) * 0.48
                    if f.corner_radius > max_r:
                        f.corner_radius = round(max_r, 2)
        elif f.type in ("top_face", "contour"):
            f.x = round(lx / 2.0, 2)
            f.y = round(ly / 2.0, 2)
            f.length = lx
            f.width = ly

    # 检测并自动排开相互重叠的孔（常见 AI 失误：把两个孔都放在中心点）
    # 只对比启用孔：清空后残留的 enabled=false 占位不算实体，也不该把真实孔位挤走。
    active_holes = [h for h in holes if h.enabled]

    def _hole_overlap(a: FeatureItem, b: FeatureItem) -> bool:
        dist = math.hypot(a.x - b.x, a.y - b.y)
        return dist < ((a.diameter or 8.0) + (b.diameter or 8.0)) / 2.0 + 3.0

    if len(active_holes) >= 2:
        has_overlap = any(
            _hole_overlap(active_holes[i], active_holes[j])
            for i in range(len(active_holes))
            for j in range(i + 1, len(active_holes))
        )
        if has_overlap:
            # 旧版一有冲突就把全部孔沿中心线重新排成一列（15 个孔间距 2.8mm 全叠一起）——太粗暴。
            # 先只挪冲突孔：绕原位按 3mm 环、24 方向找最近可放位置（避让其他孔与型腔/槽），
            # 找不到才退回旧的整列排布。
            _block_boxes = [b for b in (
                _feature_bbox_2d(f) for f in part.features if f.enabled and f.type != "hole"
            ) if b is not None]
            moved = 0
            for h in active_holes:
                if not any(_hole_overlap(h, o) for o in active_holes if o is not h):
                    continue
                r = (h.diameter or 8.0) / 2.0
                m = r + 4.0
                spot = None
                for ring in range(1, 20):
                    rad = ring * 3.0
                    for k in range(24):
                        ang = 2.0 * math.pi * k / 24.0
                        cx = round(h.x + rad * math.cos(ang), 2)
                        cy = round(h.y + rad * math.sin(ang), 2)
                        if cx < m or cy < m or cx > lx - m or cy > ly - m:
                            continue
                        if any(o is not h and math.hypot(cx - o.x, cy - o.y) < r + (o.diameter or 8.0) / 2.0 + 3.0 for o in active_holes):
                            continue
                        if any(not _boxes_clear((cx - r, cy - r, cx + r, cy + r), ob, 1.0) for ob in _block_boxes):
                            continue
                        spot = (cx, cy)
                        break
                    if spot is not None:
                        break
                if spot is not None:
                    h.x, h.y = spot
                    moved += 1
            if moved:
                notes.append(f"检测到孔重叠，已将 {moved} 个冲突孔移到最近可用位置。")
            still = any(
                _hole_overlap(active_holes[i], active_holes[j])
                for i in range(len(active_holes))
                for j in range(i + 1, len(active_holes))
            )
            if still:
                n = len(active_holes)
                for idx, h in enumerate(active_holes):
                    h.x = round(lx * (idx + 1) / (n + 1), 2)
                    h.y = round(ly / 2.0, 2)
                notes.append(f"检测到 AI 初始排布的 {n} 个孔存在重叠，已自动沿中心线均匀错开排布。")

    # 同步毛坯形状与尺寸，避免矩形工件残留圆形棒料毛坯（“圆套长方体”）
    if part.part_shape == "rectangular" and part.stock_shape == "cylindrical":
        part.stock_shape = "rectangular"
        part.stock_diameter = None
    elif part.part_shape == "circular" and part.stock_shape == "cylindrical":
        d_stock = max(lx, ly) + 6.0
        part.stock_diameter = max(part.stock_diameter or 0.0, d_stock)
        part.stock_x = part.stock_diameter
        part.stock_y = part.stock_diameter

    part.stock_x = max(part.stock_x, lx)
    part.stock_y = max(part.stock_y, ly)
    part.stock_z = max(part.stock_z, lz + part.stock_top_allowance)
    return part, notes


def _sync_sketches_with_features(part: PartModel) -> PartModel:
    """参数化草图与 3D 特征双向同步：跟随特征位置/尺寸变化并自动清理已失效的残留草图印子。"""
    if not part.sketch_entities:
        return part
    feat_map = {f.id: f for f in part.features}
    next_sk: list[SketchEntity] = []
    changed = False
    for sk in part.sketch_entities:
        if not sk.linked_feature_id:
            next_sk.append(sk)
            continue
        feat = feat_map.get(sk.linked_feature_id)
        if feat is None:
            changed = True
            continue
        if sk.kind == "circle":
            nd = feat.diameter if feat.diameter is not None else (sk.diameter or 10.0)
            ncx, ncy = round(feat.x, 2), round(feat.y, 2)
            if sk.cx != ncx or sk.cy != ncy or sk.diameter != nd:
                changed = True
                next_sk.append(sk.model_copy(update={"cx": ncx, "cy": ncy, "diameter": nd, "label": f"圆 Ø{nd:g}"}))
            else:
                next_sk.append(sk)
        elif sk.kind in ("rect", "slot"):
            nw = feat.length if feat.length is not None else (sk.width or 20.0)
            nh = feat.width if feat.width is not None else (sk.height or 16.0)
            ncx, ncy = round(feat.x, 2), round(feat.y, 2)
            nr = feat.corner_radius
            if sk.cx != ncx or sk.cy != ncy or sk.width != nw or sk.height != nh or sk.corner_radius != nr:
                changed = True
                next_sk.append(sk.model_copy(update={"cx": ncx, "cy": ncy, "width": nw, "height": nh, "corner_radius": nr}))
            else:
                next_sk.append(sk)
        elif sk.kind == "polygon" and len(sk.points) >= 3:
            xs = [p[0] for p in sk.points]
            ys = [p[1] for p in sk.points]
            dx = feat.x - (min(xs) + max(xs)) / 2.0
            dy = feat.y - (min(ys) + max(ys)) / 2.0
            if math.hypot(dx, dy) > 0.05:
                changed = True
                next_sk.append(sk.model_copy(update={"points": [[round(p[0] + dx, 2), round(p[1] + dy, 2)] for p in sk.points]}))
            else:
                next_sk.append(sk)
        else:
            next_sk.append(sk)
    return part.model_copy(update={"sketch_entities": next_sk}) if changed else part


def _detect_prompt_ambiguity(
    prompt: str,
    current_part: Optional[PartModel],
) -> Optional[ClarificationPrompt]:
    """
    在真正修改 3D 模型前，先识别高频 CNC 工程歧义（如多孔“边缘距离”究竟指两孔之间还是距工件边缘、
    “倒角”究竟指 45° C 斜角还是圆润 R 圆角），主动返回可点击选项请用户确认，避免 AI 盲目猜测。
    """
    p = (prompt or "").strip()
    if not p:
        return None
    # 若本身是明确澄清后的指令或撤销/删除指令，直接放行
    if any(k in p for k in ("撤销", "撤回", "重做", "清空", "删掉", "删除", "明确按")):
        return None

    # 歧义 1：多孔 + 模糊“边缘距离 / 边距 / 距离边缘 X mm”
    has_multi_holes = bool(re.search(r"([2-9两二三四五六七八]\s*个?孔|多孔|阵列孔|对孔|双孔|两孔|四孔)", p))
    m_edge_dist = re.search(r"(?:空?边缘距离|距离边缘|边缘距|边距)\s*[为是约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", p)
    has_explicit_ref = any(
        k in p
        for k in (
            "两孔之间",
            "两个孔之间",
            "两个孔的边缘",
            "两孔的边缘",
            "孔与孔",
            "孔间",
            "孔净距",
            "孔边缘净距",
            "距离工件边",
            "距工件边",
            "距板边",
            "距外边",
            "距离外边",
            "工件边缘",
            "圆心距",
            "中心距",
            "不是距离工件",
        )
    )
    if has_multi_holes and m_edge_dist and not has_explicit_ref:
        dist_val = m_edge_dist.group(1)
        return ClarificationPrompt(
            question=f"你提到的「边缘距离 {dist_val} mm」具体指哪一种？点选即可直接生成：",
            options=[
                ClarificationOption(
                    label=f"两个孔之间的边缘净距 {dist_val} mm",
                    description=f"孔与孔之间留 {dist_val} mm 实体壁厚（中心距 = 孔径 + {dist_val} mm），整体居中排布",
                    resolved_prompt=f"{p}（明确按：两孔之间的边缘净距为 {dist_val}mm，中心距=孔径+{dist_val}mm，整体居中排布）",
                ),
                ClarificationOption(
                    label=f"孔边缘距离工件外边缘 {dist_val} mm",
                    description=f"每个孔外边贴近零件四周外边，留 {dist_val} mm 边距",
                    resolved_prompt=f"{p}（明确按：孔边缘距离工件外边缘 {dist_val}mm）",
                ),
                ClarificationOption(
                    label=f"两孔圆心中心距为 {dist_val} mm",
                    description=f"孔圆心到孔圆心直接相距 {dist_val} mm（仅适合小孔）",
                    resolved_prompt=f"{p}（明确按：两孔圆心中心距为 {dist_val}mm）",
                ),
            ],
        )

    # 歧义 2：仅说“倒角 X mm”，未指明 C 45° 斜角还是 R 圆润圆角
    m_bevel = re.search(r"倒角\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", p)
    has_bevel_kind = bool(
        re.search(r"([CcRr]\s*\d|斜角|45|圆角|圆润|弧角|沉孔|倒圆|圆弧)", p)
    )
    if m_bevel and not has_bevel_kind:
        bv = m_bevel.group(1)
        return ClarificationPrompt(
            question=f"你说的「倒角 {bv} mm」需要哪种加工形状？",
            options=[
                ClarificationOption(
                    label=f"45° 直斜角（C{bv}）",
                    description="标准机械 45° 斜面去毛刺，用倒角刀加工",
                    resolved_prompt=f"{p}（明确按：45°直斜角 C{bv}）",
                ),
                ClarificationOption(
                    label=f"圆润圆弧角（R{bv}）",
                    description="光滑顺手的圆弧过渡，自动配球头刀精修",
                    resolved_prompt=f"{p}（明确按：圆润圆角 R{bv}）",
                ),
            ],
        )

    return None




def _guard_rebuild_against_regression(old_part: PartModel, new_part: PartModel, prompt: str) -> tuple[PartModel, list[str]]:
    """防止 AI 整份重吐 part 时“莫名其妙把模型复原”/静默丢掉已有状态。

    - 始终保留 AI 声称之外但不应丢失的状态：夹具、基准孔、原始网格、草图纸、毛坯模式等。
    - 若用户没有说删除/清空/重做/替换，却少了旧特征，就把缺失的旧特征补回。
    """
    notes: list[str] = []
    if old_part.fixtures:
        new_part.fixtures = [f.model_copy(deep=True) for f in old_part.fixtures]
    if old_part.datum_hole_id and not new_part.datum_hole_id:
        new_part.datum_hole_id = old_part.datum_hole_id
    if old_part.custom_mesh_positions and not new_part.custom_mesh_positions:
        new_part.custom_mesh_positions = list(old_part.custom_mesh_positions)
    if old_part.sketch_entities and not new_part.sketch_entities:
        new_part.sketch_entities = [s.model_copy(deep=True) for s in old_part.sketch_entities]
    if not old_part.has_stock:
        new_part.has_stock = False
        new_part.stock_x, new_part.stock_y, new_part.stock_z = new_part.length_x, new_part.width_y, new_part.thickness_z
        new_part.stock_top_allowance = 0.0
    destructive = any(k in (prompt or "") for k in (
        "删除", "删掉", "删了", "去掉", "移除", "清空", "重做", "重置", "从头", "换成", "替换", "不要了",
    ))
    if not destructive:
        known = {f.id for f in new_part.features}
        missing = [f for f in old_part.features if f.id not in known and f.id not in (prompt or "") and f.name not in (prompt or "")]
        _envelope_changed = any(
            abs(a - b) > 0.5
            for a, b in (
                (old_part.length_x, new_part.length_x),
                (old_part.width_y, new_part.width_y),
                (old_part.thickness_z, new_part.thickness_z),
            )
        )
        _shape_changed = old_part.part_shape != new_part.part_shape
        if missing and (_envelope_changed or _shape_changed):
            # 整件尺寸或外形变了（如 90×116×10 → 600×200×20，或同尺寸矩形改圆盘）：
            # 旧特征坐标是相对旧毛坯算的，直接补回会和新件特征大面积重叠，按整件重做处理。
            reason = (
                f"零件外形已由 {old_part.part_shape} 变为 {new_part.part_shape}"
                if _shape_changed and not _envelope_changed
                else f"零件尺寸已由 {old_part.length_x:g}×{old_part.width_y:g}×{old_part.thickness_z:g} "
                     f"变为 {new_part.length_x:g}×{new_part.width_y:g}×{new_part.thickness_z:g}"
            )
            notes.append(
                f"{reason}，按整件重做处理：未沿用 {len(missing)} 个旧特征（旧坐标已不适用，避免与新特征重叠）"
            )
        elif missing:
            new_part.features.extend(f.model_copy(deep=True) for f in missing)
            names = "、".join(f.name for f in missing[:3])
            notes.append(f"已阻止疑似复原：保留了 {len(missing)} 个既有特征（{names}）")
    return new_part, notes


# 不是「会生成 3D 实体」的特征：top_face 只是飞面工序，chamfer_edge / fillet_edge 只是边修饰；
# 清空后残留的禁用占位特征（enabled=false）也不算本体。与前端 partBodyState.ts 的判定保持一致。
_NON_BODY_FEATURE_TYPES = frozenset({"top_face", "chamfer_edge", "fillet_edge"})


def _part_has_enabled_body_geometry(part: PartModel) -> bool:
    """是否存在真正会生成 3D 实体的启用特征（清空后残留的禁用占位特征不算）。"""
    return any(
        f.enabled is not False and f.type not in _NON_BODY_FEATURE_TYPES
        for f in part.features
    )


def _infer_has_body(part: PartModel) -> PartModel:
    """清空（has_body=false）后 AI 建模/草图拉伸新增了启用几何特征 → 自动把本体标志补回 true。

    根因：清空会把 has_body/has_stock 置 false；离线兜底增量分支直接 current_part.model_copy()，
    新特征塞进 part.features 了但 has_body 还是 false；前端 Viewport3D 只在 has_body !== false 时
    渲染实体 → 用户看到「空坐标系（待草图拉伸）」。这里做确定性兜底：只要有启用几何特征就必须有本体。
    """
    if part.has_body is False and _part_has_enabled_body_geometry(part):
        part.has_body = True
    return part

_FEATURE_COUNT_NUM_RE = r"(?:[0-9]+|十几|二十几|三十几|四十几|五十几|几十|[零一二两三四五六七八九十]+)"
_FEATURE_COUNT_AFTER_RE = re.compile(
    rf"({_FEATURE_COUNT_NUM_RE})\s*(?:多)?\s*(?:个|道|条|项)?\s*(?:以上|左右)?\s*(?:的)?\s*(?:加工)?特征"
)
_FEATURE_COUNT_BEFORE_RE = re.compile(
    rf"特征[^0-9零一二两三四五六七八九十\n]{{0,18}}?({_FEATURE_COUNT_NUM_RE})\s*(?:个|道|条|项)"
)


def _feature_count_token_to_int(token: str) -> Optional[int]:
    """把「20 / 二十 / 十几」这类特征数量词转成整数（失败返回 None）。"""
    tok = (token or "").strip()
    if not tok:
        return None
    if tok.isdigit():
        return int(tok)
    fuzzy = {"十几": 15, "二十几": 25, "三十几": 35, "四十几": 45, "五十几": 55, "几十": 40}
    if tok in fuzzy:
        return fuzzy[tok]
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if "十" in tok:
        tens_s, _, ones_s = tok.partition("十")
        if tens_s and tens_s not in digits:
            return None
        if ones_s and ones_s not in digits:
            return None
        tens = digits[tens_s] if tens_s else 1
        return tens * 10 + (digits[ones_s] if ones_s else 0)
    return digits.get(tok) if len(tok) == 1 else None


def _requested_feature_count(prompt: str) -> Optional[int]:
    """解析「特征太少了…至少需要十几个、20 个特征吧」这类诉求的目标特征数量。

    没提具体数量但明显嫌少（「特征太少 / 多一点 / 再多来点特征」）→ 默认补到 12 道。
    不涉及特征数量的普通建模话术返回 None，避免误伤既有离线解析。
    """
    txt = prompt or ""
    if "特征" not in txt:
        return None
    vals: list[int] = []
    for rx in (_FEATURE_COUNT_AFTER_RE, _FEATURE_COUNT_BEFORE_RE):
        for m in rx.finditer(txt):
            v = _feature_count_token_to_int(m.group(1))
            if v is not None and v >= 2:
                vals.append(v)
    if vals:
        return min(200, max(vals))
    if re.search(r"特征.{0,4}(?:太少|不够|太少|多一点|多点|多一些|多些|要多)|(?:多点|多一些|多来点|多来些|再加点|增加).{0,3}特征", txt):
        return 12
    return None


def _feature_bbox_2d(f: FeatureItem) -> Optional[tuple[float, float, float, float]]:
    """离线补特征时用于避让的 2D 包围盒；不占平面位置（飞面/外轮廓/边修饰等）返回 None。"""
    if f.type in (
        "top_face", "contour", "chamfer_edge", "fillet_edge",
        "surface_rough", "surface_waterline", "surface_finish",
        "shell", "revolve", "sweep", "loft",
    ):
        return None
    if f.polygon_points and len(f.polygon_points) >= 3:
        xs = [float(p[0]) for p in f.polygon_points if isinstance(p, (list, tuple)) and len(p) >= 2]
        ys = [float(p[1]) for p in f.polygon_points if isinstance(p, (list, tuple)) and len(p) >= 2]
        if xs and ys:
            return (min(xs), min(ys), max(xs), max(ys))
    if f.type == "hole" or (f.type == "boss" and f.boss_shape == "circle"):
        r = float(f.diameter or 0.0) / 2.0
        if r > 0:
            return (f.x - r, f.y - r, f.x + r, f.y + r)
        return None
    w = float(f.length or f.diameter or 0.0)
    h = float(f.width or f.diameter or 0.0)
    if w > 0 and h > 0:
        return (f.x - w / 2.0, f.y - h / 2.0, f.x + w / 2.0, f.y + h / 2.0)
    return None


def _boxes_clear(a: tuple[float, float, float, float], b: tuple[float, float, float, float], gap: float) -> bool:
    return (
        a[2] + gap <= b[0] or b[2] + gap <= a[0]
        or a[3] + gap <= b[1] or b[3] + gap <= a[1]
    )


def _enrich_feature_count_from_prompt(part: PartModel, prompt: str) -> tuple[PartModel, list[str]]:
    """按用户「至少 N 个特征」的诉求确定性补齐数量（离线兜底与在线结果共用）。

    用户说「特征太少了，至少需要十几个、20 个特征吧」时：
    - 离线正则解析原本只认识孔/槽/刻字关键词 → 原样复制上一轮 3 道特征；
    - 在线模型也可能只给 16 道，不到用户要的下限。
    这里按尺寸确定性补：四角螺纹安装孔 → 边缘定位孔 → 直槽 → 型腔/六角腔 → 网格工艺孔。
    候选全部做 2D 包围盒避让（孔-孔留 ≥3mm、其他 ≥1.5mm）和边界留白（孔 d/2+4、腔槽 3mm），
    保证不动既有特征、不被 _sanitize_ai_part 再挪位 / 触发全孔重排。放不下就换位置，补到目标为止。
    """
    target = _requested_feature_count(prompt)
    if target is None or len(part.features) >= target:
        return part, []

    target = min(120, target)
    part = part.model_copy(deep=True)
    lx, ly, lz = float(part.length_x), float(part.width_y), float(part.thickness_z)
    boxes = [b for b in (_feature_bbox_2d(f) for f in part.features) if b is not None]
    added: list[FeatureItem] = []
    used_ids = {f.id for f in part.features}
    seq = 0

    def _remaining() -> int:
        return target - len(part.features) - len(added)

    def _add(cand: FeatureItem) -> bool:
        nonlocal seq
        if _remaining() <= 0:
            return False
        b = _feature_bbox_2d(cand)
        if b is None:
            return False
        edge = 4.0 if cand.type == "hole" else 3.0
        if b[0] < edge - 1e-6 or b[1] < edge - 1e-6 or b[2] > lx - edge + 1e-6 or b[3] > ly - edge + 1e-6:
            return False
        for ob in boxes:
            if not _boxes_clear(b, ob, 3.0 if cand.type == "hole" else 1.5):
                return False
        seq += 1
        fid = f"f_nl_add_{seq}"
        while fid in used_ids:
            seq += 1
            fid = f"f_nl_add_{seq}"
        cand.id = fid
        used_ids.add(fid)
        added.append(cand)
        boxes.append(b)
        return True

    # ① 四角螺纹安装孔（标准 M4 底孔 Ø3.3，板小用 M3）
    if _remaining() > 0 and min(lx, ly) >= 26:
        tap_d, tap_spec = (3.3, "M4") if min(lx, ly) >= 30 else (2.5, "M3")
        m_tap = tap_d / 2.0 + 4.0
        for cx, cy in ((m_tap, m_tap), (lx - m_tap, m_tap), (m_tap, ly - m_tap), (lx - m_tap, ly - m_tap)):
            if _remaining() <= 0:
                break
            _add(FeatureItem(
                id="", name=f"四角 {tap_spec} 螺纹安装孔", type="hole",
                x=round(cx, 2), y=round(cy, 2), diameter=tap_d, depth=lz, through=True,
                thread_spec=tap_spec, hole_strategy="peck_drill", chamfer=0.3,
            ))

    # ② 直槽：1mm 步进扫中轴/侧带找空位（横槽在上下空带，纵槽在左右空带；最多补 4 条）
    if _remaining() > 0 and lx >= 30 and ly >= 30:
        slot_w = round(max(4.0, min(6.0, min(lx, ly) * 0.12)), 2)
        slot_len = round(min(lx * 0.45, ly * 0.45, 22.0), 1)
        slot_dep = round(max(0.8, min(lz - 0.8, lz * 0.45)), 2)
        _n_slot = 0
        for _cy in range(int(3 + slot_w / 2.0), int(ly - 3 - slot_w / 2.0) + 1):
            if _remaining() <= 0 or _n_slot >= 4:
                break
            if _add(compile_parametric_spec(
                {"shape": "slot", "length": slot_len, "width": slot_w, "depth": slot_dep,
                 "x": lx / 2.0, "y": float(_cy), "name": f"横向直槽 {slot_len:g}×{slot_w:g}"},
                part, id_prefix="tmp_slot_h",
            )[0]):
                _n_slot += 1
        for _cx in range(int(3 + slot_w / 2.0), int(lx - 3 - slot_w / 2.0) + 1):
            if _remaining() <= 0 or _n_slot >= 4:
                break
            _rot_slot = compile_parametric_spec(
                {"shape": "slot", "length": slot_len, "width": slot_w, "depth": slot_dep,
                 "x": float(_cx), "y": ly / 2.0, "rotation_deg": 90.0,
                 "name": f"纵向直槽 {slot_len:g}×{slot_w:g}"},
                part, id_prefix="tmp_slot_v",
            )[0]
            # _sanitize_ai_part 的槽边界钳制按 length/width 当作 X/Y 包络；旋转 90° 后要交换回来，
            # 否则纵向槽会被当成 20mm 宽的横槽强行夹到中间，落点与避让判断全错位。
            _rot_slot.length, _rot_slot.width = _rot_slot.width, _rot_slot.length
            if _add(_rot_slot):
                _n_slot += 1

    # ③ 小矩形浅腔（扫描空位，最多补 2 个）
    if _remaining() > 0 and lx >= 30 and ly >= 30:
        pkt_len = round(min(8.0, min(lx, ly) * 0.14), 1)
        pkt_wid = pkt_len
        pkt_dep = round(max(0.8, min(lz * 0.4, 2.5)), 2)
        _n_pkt = 0
        for _cy in range(int(3 + pkt_wid / 2.0), int(ly - 3 - pkt_wid / 2.0) + 1, 2):
            if _remaining() <= 0 or _n_pkt >= 2:
                break
            for _cx in range(int(3 + pkt_len / 2.0), int(lx - 3 - pkt_len / 2.0) + 1, 2):
                if _remaining() <= 0 or _n_pkt >= 2:
                    break
                if _add(FeatureItem(
                    id="", name=f"矩形浅腔 {pkt_len:g}×{pkt_wid:g} 深{pkt_dep:g}", type="pocket",
                    x=float(_cx), y=float(_cy),
                    length=pkt_len, width=pkt_wid, depth=pkt_dep, corner_radius=2.0,
                )):
                    _n_pkt += 1
                    break

    # ④ 六角盲腔（参数化内核精确生成顶点）
    if _remaining() > 0 and min(lx, ly) >= 28:
        hex_d = round(min(8.0, min(lx, ly) * 0.18), 1)
        _n_hex = 0
        for _cy in range(int(3 + hex_d / 2.0), int(ly - 3 - hex_d / 2.0) + 1, 2):
            if _remaining() <= 0 or _n_hex >= 1:
                break
            for _cx in range(int(3 + hex_d / 2.0), int(lx - 3 - hex_d / 2.0) + 1, 2):
                if _add(compile_parametric_spec(
                    {"shape": "polygon", "sides": 6, "diameter": hex_d,
                     "depth": round(max(0.8, min(lz * 0.4, 2.0)), 2),
                     "x": float(_cx), "y": float(_cy), "name": f"六角盲腔 Ø{hex_d:g}"},
                    part, id_prefix="tmp_hex",
                )[0]):
                    _n_hex += 1
                    break

    # ⑤ 网格工艺孔：前面结构特征放完后，1mm 步进找剩余空位补足数量
    #    先用大孔，占满后再退到 Ø2.5 / Ø2.0 小定位孔，保证「至少 N 个特征」尽量补满。
    if _remaining() > 0:
        for gd in (3.3 if min(lx, ly) >= 30 else 2.5, 2.5, 2.0):
            if _remaining() <= 0:
                break
            gm = gd / 2.0 + 4.0
            for _gy in range(int(round(gm)), int(ly - gm) + 1):
                if _remaining() <= 0:
                    break
                for _gx in range(int(round(gm)), int(lx - gm) + 1):
                    if _remaining() <= 0:
                        break
                    _add(FeatureItem(
                        id="", name=f"工艺定位孔 Ø{gd:g}", type="hole",
                        x=float(_gx), y=float(_gy),
                        diameter=gd, depth=round(max(0.8, min(lz - 0.8, 2.4)), 2),
                        through=False, hole_strategy="peck_drill",
                    ))

    if added:
        part.features.extend(added)
        type_counts: dict[str, int] = {}
        for f in added:
            type_counts[f.type] = type_counts.get(f.type, 0) + 1
        detail = "、".join(f"{k}×{v}" for k, v in type_counts.items())
        notes = [f"按「特征多一点」要求自动补充 {len(added)} 道特征（{detail}），共 {len(part.features)} 道"]
        return part, notes
    return part, []


def self_check_part_against_prompt(part: PartModel, prompt: str) -> list[str]:
    """AI 干完活自检：用户话里的数量 / 孔径 / 尺寸 / 方阵要求 vs 实际几何，返回不一致问题列表（空=通过）。"""
    issues: list[str] = []
    txt = prompt or ""
    holes = [f for f in part.features if f.type == "hole" and f.enabled]

    # 1) 方阵 / 孔距核对
    if re.search(r"方阵|方形|正方形|孔距", txt) and holes:
        mm = re.search(r"(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)", txt)
        if mm:
            sq_dx, sq_dy = float(mm.group(1)), float(mm.group(2))
            from collections import defaultdict as _dd
            _groups: dict[float, list] = _dd(list)
            for h in holes:
                _groups[round(h.diameter or 0.0, 1)].append(h)
            checked = False
            for _dia, grp in _groups.items():
                if len(grp) != 4:
                    continue
                checked = True
                xs = sorted({round(h.x, 1) for h in grp})
                ys = sorted({round(h.y, 1) for h in grp})
                if len(xs) < 2 or len(ys) < 2:
                    issues.append(f"4 个 Ø{_dia:g} 孔排成一条线，不是 {sq_dx:g}×{sq_dy:g} 方阵")
                else:
                    sx = round(xs[-1] - xs[0], 1)
                    sy = round(ys[-1] - ys[0], 1)
                    if abs(sx - sq_dx) > 1.0 or abs(sy - sq_dy) > 1.0:
                        issues.append(f"4 孔间距 {sx:g}×{sy:g}，与要求的 {sq_dx:g}×{sq_dy:g} 不符")
                break
            if not checked and len(holes) < 4:
                issues.append(f"要求 {sq_dx:g}×{sq_dy:g} 方阵，但只有 {len(holes)} 个孔")

    # 2) 孔数量（N 个 ... 孔）
    _cn = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    mq = re.search(r"([0-9]+|[一二两三四五六七八九十])\s*个\s*[^，。；、]{0,6}?孔", txt)
    if mq and holes:
        tok = mq.group(1)
        exp_n = int(tok) if tok.isdigit() else _cn.get(tok, 0)
        if exp_n and len(holes) != exp_n:
            issues.append(f"说 {exp_n} 个孔，实际有 {len(holes)} 个")

    # 3) 直径核对（要求提到 ØX 但没有任何孔匹配）
    if holes:
        for md in re.finditer(r"(?:Ø|φ|Φ)\s*([0-9]+(?:\.[0-9]+)?)", txt):
            want_d = float(md.group(1))
            if want_d < 0.5:
                continue
            if not any(abs((h.diameter or 0.0) - want_d) <= 0.15 for h in holes):
                got = sorted({round(h.diameter or 0.0, 1) for h in holes})
                issues.append(f"要求 Ø{want_d:g} 的孔，实际孔径是 {got}")
                break

    # 4) 外框尺寸（长×宽×厚）
    mdims = re.search(r"(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)\s*(?:[×xX*]\s*(\d+(?:\.\d+)?))?", txt)
    if mdims:
        dl = float(mdims.group(1))
        dw = float(mdims.group(2))
        dh = float(mdims.group(3)) if mdims.group(3) else None
        # 只在数字看起来像外形尺寸时比较（排除 31×31 孔距这类）
        is_spacing = bool(re.search(r"孔距|方阵|孔间|间距", txt))
        if not is_spacing and dl >= 10 and dw >= 10:
            dims_ok = (abs(dl - part.length_x) <= 0.8 and abs(dw - part.width_y) <= 0.8) or (
                abs(dl - part.width_y) <= 0.8 and abs(dw - part.length_x) <= 0.8
            )
            if not dims_ok:
                issues.append(f"说 {dl:g}×{dw:g}，实际板子 {part.length_x:g}×{part.width_y:g}")
            if dh is not None and dh >= 1 and abs(dh - part.thickness_z) > 0.5:
                issues.append(f"说厚 {dh:g}，实际厚 {part.thickness_z:g}")

    # 5) 螺纹规格
    mt = re.search(r"\b(M(?:3|4|5|6|8|10|12))\b", txt, re.IGNORECASE)
    if mt and any(k in txt for k in ("螺纹", "攻丝", "牙孔")):
        ts = mt.group(1).upper()
        if not any((h.thread_spec or "").upper() == ts for h in holes):
            issues.append(f"要求 {ts} 螺纹孔，但孔没设 thread_spec")

    # 6) 特征总数下限：用户明确要「至少 N 个特征」时核对实际数量
    _want_n = _requested_feature_count(txt)
    if _want_n and len(part.features) < _want_n:
        issues.append(f"要求至少 {_want_n} 个特征，实际只有 {len(part.features)} 个")

    return issues

async def build_part_from_prompt(
    prompt: str,
    current_part: Optional[PartModel],
    ai_config: Optional[AIProviderConfig],
    chat_history: Optional[list[AIChatTurn]] = None,
    recent_actions: Optional[list[str]] = None,
    mentions: Optional[list[MentionRef]] = None,
    tools: Optional[list[ToolItem]] = None,
    on_delta=None,
) -> TextToCADResponse:
    """
    核心功能：用大白话直接 AI 精确建模（支持从零形容毛坯/飞面/钻孔/R角/螺旋镗孔/外轮廓/刻字，也支持多轮记忆、相对修改、歧义主动询问选项与撤销/重做）。
    优先调用 DeepSeek deepseek-flash（官方 json_object 模式），不可用时自动走离线中文自然语言几何解析兜底。
    """
    # 0. 「整体清空 / 空白文档」确定性处理：LLM 曾出现说已清空但 part.has_body 仍是 True 的情况
    _clear_words = ("整体清空", "全部清空", "清空全部", "清空一切", "清空所有", "全空", "清空文档", "清空整个", "全部删除", "删除全部", "删光", "全删", "删空")
    if any(k in (prompt or "") for k in _clear_words):
        _base = (current_part if current_part is not None else DEFAULT_BLANK_PART).model_copy(deep=True)
        _cleared = _base.model_copy(
            update={
                "has_body": False,
                "has_stock": False,
                "custom_mesh_positions": None,
                "features": [],
                "sketch_entities": [],
                "datum_planes": [],
                "fixtures": [],
                "edge_fillet": 0.0,
                "edge_chamfer": 0.0,
                "top_fillet": 0.0,
                "corner_fillets": {},
                "edge_chamfers": {},
                "top_edge_fillets": {},
            }
        )
        return TextToCADResponse(
            used_live_ai=False,
            provider_label="确定性清空",
            part=_cleared,
            summary="已清空零件实体与毛坯，恢复空白建模环境",
            parsed_steps=["已删除全部特征 / 草图 / 基准面", "毛坯与实体均已清空"],
        )
    # 0. 先做工程歧义快检：遇到典型歧义（如多孔“边缘距离”基准不清）直接给出可点击选项，绝不盲目瞎改模型
    quick_clarify = _detect_prompt_ambiguity(prompt, current_part)
    if quick_clarify is not None:
        return TextToCADResponse(
            used_live_ai=False,
            provider_label="工程语义澄清",
            part=current_part or DEFAULT_BLANK_PART.model_copy(deep=True),
            summary=quick_clarify.question,
            parsed_steps=[opt.label for opt in quick_clarify.options],
            needs_clarification=True,
            clarification=quick_clarify,
        )

    provider, base_url, api_key, model, temperature = _resolve_effective_config(ai_config)

    if api_key or provider == "ollama":
        system_prompt = (
            "你是资深三轴 CNC 机械 CAD 建模与工艺工程师。用户会用大白话描述毛坯大小、材料、飞面深度、哪里钻孔/盲孔/通孔/螺旋镗孔、哪里铣槽/型腔、R角多大、外轮廓形状、哪里刻字，或要求撤销/删除此前操作。\n"
            "请将其精准转换为结构化 3D 零件 JSON（坐标系：零件左下角为 (0,0)，右上角为 (length_x, width_y)，所有尺寸单位均为 mm）。\n"
            "【关键规则，必须严格遵守】：\n"
            "1. 盲孔 vs 通孔：若用户指定了具体孔深（如“10毫米深”“深8mm”）且该深度小于零件厚度 thickness_z，则必须是盲孔（through=false，depth=10），绝不要设为通孔！若用户没说零件厚度，默认厚度取 max(20, 最大孔深 + 8) 以保证底部有足够壁厚。\n"
            "2. 多孔排布与替换防叠加：若用户说“两个 Ø30 的孔”或“两个孔上下排列”但没给具体坐标，请沿中心线对称均匀排布（严禁坐标重合或贴近边缘壁厚不足）；并且除非用户明确说“再加/新增/追加”，否则应替换当前零件原有的孔特征为这 2 个孔，绝不要把新孔叠加在旧孔上导致变成 4 个孔！\n"
            "3. 大孔与螺纹孔工艺：直径大于 12mm 的孔默认设 hole_strategy=\"helical_bore\"；若用户要求螺纹孔/攻丝孔（如“4个M6螺纹孔”“M8攻丝孔”），请在该 hole 特征加上 `\"thread_spec\": \"M6\"`（支持 M3/M4/M5/M6/M8/M10/M12）并将 `diameter` 设为国标底孔径（M3=2.5, M4=3.3, M5=4.2, M6=5.0, M8=6.8, M10=8.5, M12=10.2），系统会自动生成底孔+G84刚性攻丝/螺纹铣削！\n"
            "4. 增量与多轮记忆：请结合对话历史与 recent_actions 理解“刚才那个/上一步/再往右移 10mm/再加深 3mm/改回 Ø12”等追问；未重新指定整体外形尺寸时，务必保留 current_part 尺寸与未冲突特征并修改原特征 ID。\n"
            "5. 撤销/选择性撤回协议：\n"
            "   - 若用户要求纯粹回退历史（如“撤销上一步 / 撤回两步 / 算了不要刚才的操作”），请在 JSON 顶层返回 `\"undo_steps\": 1`（或具体步数），`summary` 简短说明将要撤销的操作；若要求重做则返回 `\"redo_steps\": 1`。\n"
            "   - 若用户要求“选择性撤回某特征但保留后续其它修改”（如“把刚才那个孔删掉，保留后面加的槽”），请直接从 `part.features` 移除目标特征（或还原该特征旧尺寸），`undo_steps` 保持 `0`。\n"
            "6. 极简回复：`summary` 严格控制在 25 个汉字以内（直述结果，不废话），`parsed_steps` 最多 3 条简短参数要点。\n"
            "7. 歧义主动询问协议（不要盲目猜测！）：若用户指令存在明显几何歧义（例如“边距/边缘距离”分不清是孔间净距还是距工件外边、未说明通孔还是盲孔深度、排布方向不清、或两孔沉孔明显冲突），请不要瞎改模型，而是返回 `\"needs_clarification\": true` 与 `\"clarification\": {\"question\": \"一句简短提问\", \"options\": [{\"label\": \"选项标题\", \"description\": \"一句白话解释\", \"resolved_prompt\": \"结合原话写成的无歧义完整指令\"}]}`（给 2~3 个最可能选项）。若意图已明确，则 `needs_clarification` 为 `false` 直接生成模型。\n"
            "7.5 坐标系约定（绝不能把 X/Y 搞反）：X 轴=从左到右（x=0 是左边缘，x=length_x 是右边缘）；Y 轴=从前到后/俯视图向上（y=0 是前边缘，y=width_y 是后边缘）。用户说「沿 X 轴、横向、从最左到最右、左右方向、水平」→ X 轴；说「沿 Y 轴、纵向、从最上到最下、上下方向、竖直」→ Y 轴。\n"
            "7.6 贯通槽：用户说「从最左到最右 / 从左边贯通到右边 / 左右通槽」→ slot 的 spec 写 span_axis=\"x\"；「从前边贯通到后边 / 上下通槽」→ span_axis=\"y\"。此时只写 width / depth / span_axis，绝对不要自己填 x、y、length（编译器会自动 x=length_x/2、length=length_x，生成两端开口的完整贯槽多边形 + 贯穿中心线）。普通封闭槽才手填 x,y,length。\n"
            "7.7 多个槽要用 pattern 等距铺开，禁止多个槽同心中：3 条 X 轴贯槽 → pattern={\"kind\":\"linear\",\"count\":3,\"angle_deg\":90,\"spread\":true,\"margin\":8}（沿 Y 方向均布 3 条）；2 条 Y 轴贯槽 → angle_deg:0。span_axis 为 x 时 pattern 的 x 定位自动取工件中心；槽宽没指定可用 6~8mm，深度必须按原话填 depth（「2 毫米深」→ depth:2）。\n"
            "7.8 对已有特征改尺寸/深度一律用 operations 的 update_feature；绝不能整份重吐 part 把既有夹具、毛坯模式、局部圆角或其它特征覆盖丢失（那会让用户觉得模型被复原了）。\n"
            "7.9 若 part.custom_mesh_positions 存在（已导入 STL/STEP）且用户要求「3D 曲面精加工 / 自由曲面 / 曲面光面」，用 add_parametric 的 spec 增加 {\"shape\":\"surface\"}（surface_finish，平行行切）。用户说「等高 / 水线 / 陡壁」用 {\"shape\":\"surface_waterline\"}；说「3D 曲面开粗 / 粗加工」用 {\"shape\":\"surface_rough\"}。推荐先 surface_rough 开粗，再 surface_waterline 或 surface_finish 精加工。普通平面零件不要添加。\n"
            "7.10 特征数量下限：用户明确说「至少 N 个特征 / 要十几个、20 个特征 / 特征太少了」时，最终启用特征总数必须 ≥ N（当前已有特征也算数）。优先用 operations 的 add_parametric + pattern 在现有零件上批量追加（如矩形阵列 nx=2,ny=2 一次得 4 个孔），不要删旧特征重来、不要在 summary 里谎报数量；用户只嫌少没给数字时补到至少 12 个。\n"
            "8. 正多边形、圆弧槽、S形弯曲槽与阵列【强参数化编译协议，严禁手算坐标】！\n"
            "   - 当需要在现有零件（current_part != null）上新增/修改/删除特征、加阵列、加圆弧槽/弯曲槽、加六角形/星形、改倒角或尺寸时，【优先】在 JSON 顶层返回 `\"operations\": [...]` 原子操作列表（无需重吐整份 `part`，这样绝对不会意外丢掉用户已有圆角、毛坯模式或其他特征！）。\n"
            "   - 支持的原子操作 `op`：\n"
            "     • `add_parametric`（追加）或 `replace_by_type`（替换同类旧特征防叠加）：\n"
            "       `{\"op\":\"add_parametric\",\"spec\":{\"shape\":\"polygon|star|arc_slot|curved_path|hole|rect|slot\",\"action\":\"cut|boss\",\"name\":\"六角盲腔\",\"sides\":6,\"diameter\":20,\"depth\":5,\"pattern\":{\"kind\":\"circular\",\"count\":6,\"bcd\":56}}}`\n"
             "       - 形状 `shape` 完整支持：`hole`(支持 `thread_spec:\"M6\"`)、`rect`、`slot`(支持任意 `rotation_deg`；贯槽加 `span_axis:\"x\"|\"y\"`，不要手填 length)、`polygon`(`sides:3~16`, `diameter`)、`star`(`sides:5`, `inner_ratio:0.45`)、`arc_slot`(弯曲圆弧槽：`cx,cy,arc_radius,start_deg,end_deg,slot_width,depth`)、`curved_path`(S形/波浪/多点平滑弯曲槽：`control_points:[[x,y],...],slot_width,depth`)。\n"
            "       - 阵列 `pattern` 完整支持：`single`、`circular`(`count,bcd,cx,cy,start_deg,rotate_items`)、`rectangular`(`nx,ny,dx,dy` 或 `margin_x,margin_y`)、`linear`(`count,spacing,angle_deg`)、`mirror`(`axis:\"x\"|\"y\"|\"both\"`)。\n"
            "     • `update_feature`: `{\"op\":\"update_feature\",\"feature_id\":\"...\",\"dx\":10,\"dy\":0,\"diameter\":16,\"depth\":12,\"through\":false,\"chamfer\":1,\"top_fillet\":2,\"thread_spec\":\"M6\"}`\n"
            "     • `delete_feature`: `{\"op\":\"delete_feature\",\"feature_id\":\"...\"}`（也可用 `feature_name` 或 `feature_type`）\n"
            "     • `set_part_edges`: `{\"op\":\"set_part_edges\",\"edge_fillet\":8,\"corner_fillets\":{\"fr\":10},\"top_fillet\":3,\"top_edge_fillets\":{\"top_front\":2},\"edge_chamfer\":1}`\n"
            "     • `set_part_dimensions`: `{\"op\":\"set_part_dimensions\",\"length_x\":120,\"width_y\":80,\"thickness_z\":20,\"material_id\":\"al_6061\"}`\n"
            "     • `duplicate_feature` / `array_feature` / `mirror_feature`: 复制、线性阵列、镜像已有特征；例：{\"op\":\"array_feature\",\"feature_id\":\"...\",\"count\":3,\"spacing\":20,\"angle_deg\":0}。\n"
            "     • `boolean_features`: 通用布尔，对两个多边形/矩形/圆特征做并 union / 差 difference / 交 intersect：{\"op\":\"boolean_features\",\"target_id\":\"...\",\"tool_id\":\"...\",\"mode\":\"union\"}。\n"
            "     • 父子联动：feature 可设 \"parent_id\":\"<父特征id>\" + \"link_position\":true（父移动时跟随位移）/ \"link_diameter\":true（跟随父孔直径）；父特征变化后子特征自动同步。\n"
            "     • `add_sketch_constraint`: 给 2D 草图加几何约束 → {\"op\":\"add_sketch_constraint\",\"kind\":\"horizontal|vertical|parallel|perpendicular|equal_length|concentric|coincident|tangent\",\"a\":\"草图图元id\",\"b\":\"第二个图元id(双图元)\"}；系统自动求解。\n"
            "   - 草图几何约束：part.sketch_constraints 数组，每项 {\"id\":\"sc1\",\"kind\":\"horizontal|vertical|parallel|perpendicular|equal_length|concentric|coincident|tangent\",\"a\":\"草图图元id\",\"b\":\"第二个图元id(可选)\"}。也可用 operations add_sketch_constraint。\n"
            "   - 若为全新建件（无 current_part 或用户明确重做整块毛坯），除常规 `part.features` 外，也可在 `part.parametric_specs` 放入上述 `spec` 数组，系统内核会自动编译为精确几何。\n"
            "【扩展能力（可直接使用）】：\n"
            "   • 型腔开粗：在 pocket feature 上加 \"pocket_strategy\": \"adaptive\"（自适应摆线小切宽）或 \"ring\"（默认常规环切）。\n"
            "   • 3D 建模特征（只改实体，3 轴不生成刀路）：shell 抽壳（depth=壁厚）、revolve 旋转（polygon_points 剖面 + revolve_op add|cut + revolve_axis \"y\" + revolve_axis_pos 轴X + revolve_angle 360）、sweep 扫掠圆管（sweep_path + sweep_diameter + sweep_op add|cut）、loft 放样（loft_sections + loft_height + loft_op add|cut）。\n"
            "   • 清空：用户说「清空全部 / 空白文档」时，返回的 part 必须 has_body=false、has_stock=false、features=[]、sketch_entities=[]、datum_planes=[]，绝不能还留 top_face 或旧实体。\n"
            "15. 【42 步进电机 / NEMA17 固定板标准】4 个 M3 安装孔必须排成 31×31mm 方阵（相对中心 ±15.5mm，2×2），中心 Ø22 让位孔，常用板 46×46×5；孔用 Ø3.3 通孔（或 M3 螺纹）。用户只说了「42 步进电机固定板/安装板」就按这套来；方阵用 add_parametric 的 pattern {\"kind\":\"rectangular\",\"nx\":2,\"ny\":2,\"dx\":31,\"dy\":31} 一次生成 4 个孔，绝不要排成一排。\n"
            "支持的 part_shape: rectangular | circular | l_shaped | clamp_profile | freeform（若为 freeform 必须给闭合 outline_points [[x,y],...]）。\n"
            "支持的 material_id: " + _material_catalog_text() + "。\n"
            "支持的 stock_shape: rectangular | cylindrical | l_shaped | irregular_cast。\n"
            "支持的 feature type: top_face | hole | pocket | slot | contour | boss | engrave_text。\n"
            "必须严格返回合法 JSON 对象（json_object 模式）：\n"
            "{\n"
            '  "summary": "已建 120×80×22 A3钢板，含 2 个 Ø30 盲孔",\n'
            '  "undo_steps": 0,\n'
            '  "redo_steps": 0,\n'
            '  "parsed_steps": ["毛坯 120×80×22 A3钢", "顶面飞面 1.5mm", "2个 Ø30×深10 盲孔"],\n'
            '  "part": {\n'
            '    "name": "零件名称",\n'
            '    "part_shape": "rectangular",\n'
            '    "outline_points": [],\n'
            '    "length_x": 120, "width_y": 80, "thickness_z": 20,\n'
            '    "stock_shape": "rectangular", "stock_x": 124, "stock_y": 84, "stock_z": 21.5, "stock_top_allowance": 1.5,\n'
            '    "origin_mode": "top_center", "material_id": "a3_steel",\n'
            '    "features": [\n'
            '      {"id":"f_top","name":"顶面飞面","type":"top_face","x":60,"y":40,"length":120,"width":80,"depth":1.5},\n'
            '      {"id":"f_h1","name":"左盲孔 Ø30×深10","type":"hole","x":35,"y":40,"diameter":30,"depth":10,"through":false,"hole_strategy":"helical_bore"},\n'
            '      {"id":"f_h2","name":"右盲孔 Ø30×深10","type":"hole","x":85,"y":40,"diameter":30,"depth":10,"through":false,"hole_strategy":"helical_bore"}\n'
            "    ]\n"
            "  }\n"
            "}"
        )

        _tool_catalog = [t for t in (tools or []) if t.enabled is not False]
        _dynamic_note = ""  # 动态内容放 user 消息 → system 前缀每轮不变，才能吃上下文缓存（官方多轮对话文档）
        if _tool_catalog:
            _dynamic_note += (
                "【可用刀具目录】"
                + "；".join(
                    f"T{t.t_number} {t.name} id={t.id} Ø{t.diameter}mm {t.type} {t.flutes}刃 刃长{t.flute_length} 柄径{t.shank_diameter or t.diameter} R{t.corner_radius} {t.coating}"
                    for t in _tool_catalog[:40]
                )
                + "。即使没有用 @ 引用，只要用户在文字里点名「用 T5 刀 / 用 Ø6 刀 / 用 4mm 立铣刀」，"
                "也可以给最相关的 feature 设 preferred_tool_id（必须从以上真实 id 原样复制，不能编造）；"
                "仅当用户明确指名用哪把刀时才设，没说就不要设。"
            )
        if mentions:
            _tool_mentions = [m for m in mentions if m.kind == "tool"]
            _feat_mentions = [m for m in mentions if m.kind == "feature"]
            _dynamic_note += (
                "\n【@ 引用】用户在本轮消息里用 @ 引用了："
                + "；".join([f"刀具 {m.label or m.id} (id={m.id})" for m in _tool_mentions]
                           + [f"特征 {m.label or m.id} (id={m.id})" for m in _feat_mentions])
                + "。"
                "1) 若用户说「用这把刀 / 用 @ 的刀 / 用 T5 刀」等，就把该刀具作为相关特征的首选刀："
                "在这些 feature 对象上加 \"preferred_tool_id\": \"<工具的 id（原样复制，不要编造）>\"。"
                "2) 若用户只 @ 了刀具、没说用于哪些特征，则默认把它设到最相关的加工特征（如提到槽就设槽，提到全部就设 除 top_face 外的全部特征）。"
                "3) 若 @ 的是特征，则用户这轮指令默认针对该特征（feature_id 用它的 id）。"
                "4) preferred_tool_id 只能填上面 @ 中给出的 tool id，绝不能编造；没被 @ 到的对象保持原样。"
            )

        user_payload = {
            "user_description": prompt,
            "recent_actions": (recent_actions or [])[-10:],
            "current_part": _prune_empty(current_part.model_dump(exclude={"custom_mesh_positions"})) if current_part else None,
            "dynamic_note": _dynamic_note,
            "user_mentions": [m.model_dump() for m in (mentions or [])],
            "available_tools": [
                {"id": t.id, "t_number": t.t_number, "name": t.name, "type": t.type,
                 "diameter": t.diameter, "flutes": t.flutes, "flute_length": t.flute_length,
                 "shank_diameter": t.shank_diameter, "corner_radius": t.corner_radius,
                 "coating": t.coating, "material": t.material}
                for t in _tool_catalog[:40]
            ],
        }
        req_payload = {
            "model": model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                *_build_history_messages(chat_history, limit=20),
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
            "max_tokens": 4096,
        }
        if provider == "deepseek":
            req_payload["reasoning_effort"] = _reasoning_effort_for(ai_config)

        fallback_reason = ""

        async def _send_cad_payload(payload: dict):
            """发一次建模请求：流式走 SSE（顺便把 delta 回调给前端预览），非流式走带重试的普通 HTTP。"""
            if on_delta is not None:
                _st, _sc, _meta = await _post_chat_completions_stream(base_url, api_key, payload, on_delta)

                class _StreamResp:  # 适配原来的 resp.status_code / resp.json() 用法
                    status_code = _st

                    def json(self):
                        return {
                            "model": _meta.get("model", model),
                            "choices": [{
                                "message": {"content": _sc},
                                "finish_reason": _meta.get("finish_reason"),
                            }],
                            "usage": _meta.get("usage"),
                        }

                return _StreamResp()
            return await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=60.0, max_retries=2)

        try:
            resp = await _send_cad_payload(req_payload)
            if resp.status_code == 200:
                data = resp.json()
                actual_model = data.get("model", model)
                content_str = data["choices"][0]["message"].get("content") or ""
                finish_reason = _response_finish_reason(data)
                if provider == "deepseek":
                    # 空 content / finish_reason=length → 逐档降 reasoning_effort、抬 max_tokens（8192 → 16384 → 32768）。
                    # 旧版只重试一次（low=8192）；「要 20 个特征」的长思考在 low 下也可能再次花光 8192 → 仍然空。
                    for _effort, _budget in _DEEPSEEK_RETRY_LADDER:
                        if not _deepseek_needs_retry(content_str, finish_reason):
                            break
                        _retry_payload = {
                            **req_payload,
                            "reasoning_effort": _effort,
                            "max_tokens": max(int(req_payload.get("max_tokens") or 0), _budget),
                        }
                        try:
                            _retry_resp = await _send_cad_payload(_retry_payload)
                        except Exception:
                            break
                        if _retry_resp.status_code != 200:
                            break
                        _retry_data = _retry_resp.json()
                        content_str = _retry_data["choices"][0]["message"].get("content") or ""
                        finish_reason = _response_finish_reason(_retry_data)
                        data = _retry_data
                        actual_model = _retry_data.get("model", actual_model)
                parsed = _extract_json_block(content_str)
                _schema_probs = _ai_model_schema_problems(parsed)
                if _schema_probs:
                    # 结构校验没过 → 按官方多轮对话规范：把「模型原回复 + 校验报错」追加到 messages，让模型一键自修（1 轮）
                    try:
                        _fix_msgs = list(req_payload["messages"]) + [
                            {"role": "assistant", "content": content_str[:8000]},
                            {"role": "user", "content": (
                                "你上次返回的 JSON 没通过本地结构校验，问题：\n- "
                                + "\n- ".join(_schema_probs[:8])
                                + "\n请只返回修正后的完整 JSON 对象（不要解释、不要 markdown 代码块）。"
                            )},
                        ]
                        _fix_resp = await _post_chat_completions_with_retry(
                            base_url, api_key, {**req_payload, "messages": _fix_msgs}, timeout_s=60.0, max_retries=1
                        )
                        if _fix_resp.status_code == 200:
                            _fix_data = _fix_resp.json()
                            _fix_content = _fix_data["choices"][0]["message"].get("content") or ""
                            _fix_parsed = _extract_json_block(_fix_content)
                            if not _ai_model_schema_problems(_fix_parsed):
                                parsed = _fix_parsed
                                content_str = _fix_content
                                data = _fix_data
                    except Exception:
                        pass
                undo_steps = max(0, min(10, int(parsed.get("undo_steps") or 0)))
                redo_steps = max(0, min(10, int(parsed.get("redo_steps") or 0)))
                if (undo_steps > 0 or redo_steps > 0) and current_part is not None:
                    return TextToCADResponse(
                        used_live_ai=True,
                        provider_label=f"{provider.upper()} · {actual_model}",
                        part=current_part,
                        summary=str(parsed.get("summary") or (f"已撤销最近 {undo_steps} 步操作" if undo_steps else f"已重做 {redo_steps} 步操作")),
                        parsed_steps=list(parsed.get("parsed_steps") or [])[:3],
                        undo_steps=undo_steps,
                        redo_steps=redo_steps,
                    )
                if parsed.get("needs_clarification") and isinstance(parsed.get("clarification"), dict):
                    raw_c = parsed["clarification"]
                    raw_opts = raw_c.get("options") or []
                    opts = [
                        ClarificationOption(
                            label=str(o.get("label") or "确认此方案"),
                            description=str(o.get("description") or ""),
                            resolved_prompt=str(o.get("resolved_prompt") or f"{prompt}（{o.get('label', '')}）"),
                        )
                        for o in raw_opts
                        if isinstance(o, dict) and o.get("label")
                    ][:4]
                    if opts:
                        q_text = str(raw_c.get("question") or parsed.get("summary") or "请确认以下细节后再生成：")
                        return TextToCADResponse(
                            used_live_ai=True,
                            provider_label=f"{provider.upper()} · {actual_model}",
                            part=current_part or DEFAULT_BLANK_PART.model_copy(deep=True),
                            summary=q_text,
                            parsed_steps=[o.label for o in opts],
                            needs_clarification=True,
                            clarification=ClarificationPrompt(question=q_text, options=opts),
                        )
                # 优先执行原子增量操作协议 operations（修改/加阵列/加六角/加弯曲弧槽时绝不覆盖已有圆角与毛坯模式！）
                raw_ops = parsed.get("operations")
                if isinstance(raw_ops, list) and len(raw_ops) > 0:
                    base_target = current_part or DEFAULT_BLANK_PART.model_copy(deep=True)
                    part, op_logs = apply_atomic_operations(base_target, raw_ops)
                    summary_txt = str(parsed.get("summary") or f"已更新 {part.name}（{len(part.features)} 个特征）")
                    part, san_notes = _sanitize_ai_part(part)
                    part, _sk_notes = solve_sketch_constraints(part)
                    part, _lk_notes = propagate_feature_links(part, current_part)
                    san_notes = san_notes + _sk_notes + _lk_notes
                    part, repair_notes = verify_and_repair_part_consistency(part, summary_txt, prompt)
                    part = _sync_sketches_with_features(part)
                    part, count_notes = _enrich_feature_count_from_prompt(part, prompt)
                    repair_notes = repair_notes + count_notes
                    parsed_steps = list(parsed.get("parsed_steps") or op_logs or [f"共 {len(part.features)} 个特征"])[:3]
                    parsed_steps.extend([f"[校验] {n}" for n in (san_notes + repair_notes)])
                    return TextToCADResponse(
                        used_live_ai=True,
                        provider_label=f"{provider.upper()} · {actual_model}",
                        part=part,
                        summary=summary_txt,
                        parsed_steps=parsed_steps,
                        undo_steps=0,
                        redo_steps=0,
                        self_check=self_check_part_against_prompt(part, prompt),
                    )

                raw_p = parsed.get("part") or parsed
                lx = max(12.0, float(raw_p.get("length_x", current_part.length_x if current_part else 120.0)))
                ly = max(12.0, float(raw_p.get("width_y", current_part.width_y if current_part else 80.0)))
                lz = max(3.0, float(raw_p.get("thickness_z", current_part.thickness_z if current_part else 20.0)))
                top_al = max(0.0, float(raw_p.get("stock_top_allowance", current_part.stock_top_allowance if current_part else 1.0)))

                p_shape = raw_p.get("part_shape", current_part.part_shape if current_part else "rectangular")
                if p_shape not in ("rectangular", "circular", "l_shaped", "clamp_profile", "freeform"):
                    p_shape = "rectangular"
                s_shape = raw_p.get("stock_shape", current_part.stock_shape if current_part else ("cylindrical" if p_shape == "circular" else "rectangular"))
                if s_shape not in ("rectangular", "cylindrical", "l_shaped", "irregular_cast"):
                    s_shape = "rectangular"
                mat_id = raw_p.get("material_id", current_part.material_id if current_part else "a3_steel")
                if mat_id not in VALID_MATERIAL_IDS:
                    mat_id = "a3_steel"
                origin_m = raw_p.get("origin_mode", current_part.origin_mode if current_part else "top_center")
                if origin_m not in ("top_front_left", "top_center", "top_back_left", "top_front_right", "top_back_right", "datum_hole_center"):
                    origin_m = "top_center"

                outline = [
                    [float(pt[0]), float(pt[1])]
                    for pt in (raw_p.get("outline_points") or [])
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2
                ]
                if current_part is not None and "outline_points" not in raw_p and current_part.outline_points:
                    outline = [[float(pt[0]), float(pt[1])] for pt in current_part.outline_points]

                feats: list[FeatureItem] = []
                for idx, rf in enumerate(raw_p.get("features", []), start=1):
                    if not isinstance(rf, dict):
                        continue
                    ft = rf.get("type", "hole")
                    if ft not in ("top_face", "hole", "pocket", "slot", "contour", "boss", "chamfer_edge", "fillet_edge", "engrave_text", "engrave_image"):
                        continue
                    f_depth = max(0.08, float(rf.get("depth", 0.25 if ft == "engrave_text" else (lz if ft == "hole" else 8.0))))
                    # 物理一致性：若 depth 明显小于厚度，默认盲孔；未给 through 时按 depth >= lz - 0.5 推断
                    if "through" in rf and rf.get("through") is not None:
                        is_through = bool(rf.get("through")) and (f_depth >= lz - 0.5)
                    else:
                        is_through = ft == "hole" and f_depth >= lz - 0.5

                    b_shape = rf.get("boss_shape", "rect")
                    if b_shape not in ("rect", "circle", "polygon"):
                        b_shape = "rect"
                    fx_val = float(rf.get("x", lx / 2.0))
                    fy_val = float(rf.get("y", ly / 2.0))
                    f_dia = float(rf["diameter"]) if rf.get("diameter") is not None else None
                    f_wid = float(rf["width"]) if rf.get("width") is not None else None
                    f_len = float(rf["length"]) if rf.get("length") is not None else None
                    raw_poly_pts = [
                        [round(float(pt[0]), 2), round(float(pt[1]), 2)]
                        for pt in (rf.get("polygon_points") or [])
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2
                    ]
                    raw_sides = int(rf["polygon_sides"]) if rf.get("polygon_sides") is not None else None
                    if ft in ("pocket", "boss") and len(raw_poly_pts) < 3:
                        inferred_s = raw_sides or _infer_regular_polygon_sides(f"{rf.get('name', '')} {rf.get('notes', '')}")
                        if inferred_s and 3 <= inferred_s <= 16:
                            poly_dia = max(4.0, float(f_dia or f_len or f_wid or 20.0))
                            rot_deg = float(rf.get("polygon_rotation_deg", 0.0) or 0.0)
                            raw_poly_pts = _build_regular_polygon_points(fx_val, fy_val, poly_dia / 2.0, inferred_s, rot_deg)
                            f_len = round(poly_dia, 2)
                            f_wid = round(poly_dia, 2)
                            if ft == "boss":
                                b_shape = "polygon"
                    if len(raw_poly_pts) >= 3 and ft == "boss":
                        b_shape = "polygon"
                    feats.append(
                        FeatureItem(
                            id=str(rf.get("id") or f"f_nl_{idx}"),
                            name=str(rf.get("name") or f"特征 {idx}"),
                            type=ft,
                            x=fx_val,
                            y=fy_val,
                            diameter=f_dia,
                            width=f_wid,
                            length=f_len,
                            depth=f_depth,
                            through=is_through,
                            span_axis=rf.get("span_axis") if rf.get("span_axis") in ("x", "y") else None,
                            corner_radius=0.0 if len(raw_poly_pts) >= 3 else max(0.0, float(rf.get("corner_radius", 3.5 if ft in ("pocket", "slot") else 0.0))),
                            chamfer=max(0.0, float(rf.get("chamfer", 0.0))),
                            top_fillet=max(0.0, float(rf.get("top_fillet", 0.0))),
                            boss_shape=b_shape,  # type: ignore[arg-type]
                            polygon_points=raw_poly_pts,
                            engrave_strokes=[
                                [
                                    [round(float(pt[0]), 2), round(float(pt[1]), 2), round(float(pt[2]) if len(pt) >= 3 else 0.0, 2)]
                                    for pt in st
                                    if isinstance(pt, (list, tuple)) and len(pt) >= 2
                                ]
                                for st in (rf.get("engrave_strokes") or [])
                                if isinstance(st, list) and len(st) >= 2
                            ],
                            hole_strategy=rf.get("hole_strategy", "auto")
                            if rf.get("hole_strategy") in ("auto", "peck_drill", "helical_bore")
                            else "auto",
                            thread_spec=str(rf["thread_spec"]).upper().strip() if rf.get("thread_spec") else None,
                            engrave_text=str(rf.get("engrave_text", "")),
                            engrave_font_size=max(3.0, float(rf.get("engrave_font_size", 8.0))),
                            notes=str(rf.get("notes", "")),
                            preferred_tool_id=str(rf["preferred_tool_id"]).strip() if rf.get("preferred_tool_id") else None,
                            parent_id=str(rf["parent_id"]).strip() if rf.get("parent_id") else None,
                            link_position=bool(rf.get("link_position", False)),
                            link_diameter=bool(rf.get("link_diameter", False)),
                            # 尊重 AI 的启用/禁用意图（清空时 LLM 会保留 enabled=false 的禁用占位特征）
                            enabled=bool(rf.get("enabled", True)),
                        )
                    )

                has_body_val = bool(raw_p.get("has_body", True))
                if not feats and has_body_val:
                    feats.append(FeatureItem(id="f_top", name="顶面飞面", type="top_face", x=lx / 2.0, y=ly / 2.0, length=lx, width=ly, depth=max(0.5, top_al)))

                has_stock_val = (
                    current_part.has_stock
                    if (current_part is not None and "has_stock" not in raw_p)
                    else bool(raw_p.get("has_stock", True))
                )
                part = PartModel(
                    id=current_part.id if current_part is not None else f"ai_cad_{abs(hash(prompt + str(time.time()))) % 100000}",
                    name=str(raw_p.get("name") or (current_part.name if current_part is not None else "AI 大白话建模零件")),
                    source=current_part.source if current_part is not None else "preset",
                    has_body=has_body_val,
                    has_stock=has_stock_val,
                    part_shape=p_shape,  # type: ignore[arg-type]
                    outline_points=outline,
                    length_x=lx,
                    width_y=ly,
                    thickness_z=lz,
                    stock_shape=s_shape,  # type: ignore[arg-type]
                    stock_x=lx if not has_stock_val else max(lx, float(raw_p.get("stock_x", current_part.stock_x if current_part is not None else lx + 4.0))),
                    stock_y=ly if not has_stock_val else max(ly, float(raw_p.get("stock_y", current_part.stock_y if current_part is not None else ly + 4.0))),
                    stock_z=lz if not has_stock_val else max(lz, float(raw_p.get("stock_z", current_part.stock_z if current_part is not None else lz + top_al))),
                    stock_diameter=float(raw_p["stock_diameter"]) if raw_p.get("stock_diameter") else (current_part.stock_diameter if current_part is not None and current_part.stock_diameter else (max(lx, ly) + 8.0 if s_shape == "cylindrical" else None)),
                    stock_top_allowance=0.0 if not has_stock_val else top_al,
                    origin_mode=origin_m,  # type: ignore[arg-type]
                    material_id=mat_id,
                    dimensions_verified=True,
                    edge_fillet=float(raw_p.get("edge_fillet", current_part.edge_fillet if current_part is not None else 0.0)),
                    edge_chamfer=float(raw_p.get("edge_chamfer", current_part.edge_chamfer if current_part is not None else 0.0)),
                    top_fillet=float(raw_p.get("top_fillet", current_part.top_fillet if current_part is not None else 0.0)),
                    corner_fillets=dict(raw_p.get("corner_fillets") or (current_part.corner_fillets if current_part is not None else {})),
                    edge_chamfers=dict(raw_p.get("edge_chamfers") or (current_part.edge_chamfers if current_part is not None else {})),
                    top_edge_fillets=dict(raw_p.get("top_edge_fillets") or (current_part.top_edge_fillets if current_part is not None else {})),
                    sketch_entities=list(current_part.sketch_entities) if current_part is not None else [],
                    features=feats,
                    sketch_constraints=[
                        SketchConstraint(
                            id=str(c.get("id") or f"sc{_ci + 1}"),
                            kind=c["kind"],
                            a=str(c["a"]),
                            b=str(c["b"]) if c.get("b") else None,
                        )
                        for _ci, c in enumerate(raw_p.get("sketch_constraints") or [])
                        if isinstance(c, dict) and c.get("kind") in ("horizontal", "vertical", "parallel", "perpendicular", "equal_length", "concentric", "coincident", "tangent") and c.get("a")
                    ],
                )
                # 支持新建件内联 parametric_specs（如六角阵列/弯曲弧槽/星形等直接由确定性内核编译）
                raw_pspecs = raw_p.get("parametric_specs")
                if isinstance(raw_pspecs, list):
                    for s_idx, sp in enumerate(raw_pspecs, start=1):
                        if isinstance(sp, dict):
                            part.features.extend(compile_parametric_spec(sp, part, id_prefix=f"f_ps{s_idx}"))
                summary_txt = str(parsed.get("summary") or f"已更新 {part.name}（{len(part.features)} 个特征）")
                part, san_notes = _sanitize_ai_part(part)
                part, _sk_notes = solve_sketch_constraints(part)
                part, _lk_notes = propagate_feature_links(part, current_part)
                san_notes = san_notes + _sk_notes + _lk_notes
                part, repair_notes = verify_and_repair_part_consistency(part, summary_txt, prompt)
                part = _sync_sketches_with_features(part)
                if current_part is not None:
                    part, guard_notes = _guard_rebuild_against_regression(current_part, part, prompt)
                    repair_notes = repair_notes + guard_notes
                part, count_notes = _enrich_feature_count_from_prompt(part, prompt)
                repair_notes = repair_notes + count_notes
                part = _infer_has_body(part)
                parsed_steps = list(parsed.get("parsed_steps") or [f"共 {len(part.features)} 个特征"])[:3]
                parsed_steps.extend([f"[校验] {n}" for n in (san_notes + repair_notes)])
                return TextToCADResponse(
                    used_live_ai=True,
                    provider_label=f"{provider.upper()} · {actual_model}",
                    part=part,
                    summary=summary_txt,
                    parsed_steps=parsed_steps,
                    undo_steps=0,
                    redo_steps=0,
                    self_check=self_check_part_against_prompt(part, prompt),
                )
            fallback_reason = f"在线模型返回 HTTP {resp.status_code}，已自动切换离线解析兜底"
        except Exception as exc:
            fallback_reason = f"在线模型调用异常（{str(exc)[:80]}），已自动切换离线解析兜底"

        res = _offline_text_to_cad(prompt, current_part)
        if fallback_reason:
            res.parsed_steps.insert(0, fallback_reason)
        return res

    return _offline_text_to_cad(prompt, current_part)


def _offline_text_to_cad(prompt: str, current_part: Optional[PartModel]) -> TextToCADResponse:
    """断网/无 Key 时的增强中文大白话正则建模兜底（支持多轮相对偏移与纯撤销/重做）。"""
    if current_part is not None:
        if any(k in prompt for k in ("撤销", "撤回", "回到上一步")) and not any(k in prompt for k in ("但保留", "只撤", "删掉")):
            return TextToCADResponse(
                used_live_ai=False,
                provider_label="离线自然语言解析引擎",
                part=current_part,
                summary="已撤销上一步操作",
                parsed_steps=[],
                undo_steps=1,
                redo_steps=0,
            )
        if any(k in prompt for k in ("重做", "恢复撤销")) or prompt.strip().lower() == "redo":
            return TextToCADResponse(
                used_live_ai=False,
                provider_label="离线自然语言解析引擎",
                part=current_part,
                summary="已重做上一步操作",
                parsed_steps=[],
                undo_steps=0,
                redo_steps=1,
            )

        # 针对已有零件的相对追问（例如 “刚才那个孔再往右移 10mm / 再加深 4mm”）
        shift_r = re.search(r"(?:往右|向右|右移)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
        shift_l = re.search(r"(?:往左|向左|左移)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
        shift_u = re.search(r"(?:往上|向上|上移|往后)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
        shift_d = re.search(r"(?:往下|向下|下移|往前)[移动]?\s*(\d+(?:\.\d+)?)", prompt)
        delta_dep = re.search(r"(?:再加深|加深了?|深增加)\s*(\d+(?:\.\d+)?)", prompt)
        delta_dia = re.search(r"(?:再大|加大|放大|扩孔|扩)\s*(\d+(?:\.\d+)?)", prompt)
        if any((shift_r, shift_l, shift_u, shift_d, delta_dep, delta_dia)):
            next_p = current_part.model_copy(deep=True)
            targets = [f for f in next_p.features if f.type != "top_face"]
            if targets:
                tgt = targets[-1]
                dx = (float(shift_r.group(1)) if shift_r else 0.0) - (float(shift_l.group(1)) if shift_l else 0.0)
                dy = (float(shift_u.group(1)) if shift_u else 0.0) - (float(shift_d.group(1)) if shift_d else 0.0)
                tgt.x = round(max(4.0, min(next_p.length_x - 4.0, tgt.x + dx)), 2)
                tgt.y = round(max(4.0, min(next_p.width_y - 4.0, tgt.y + dy)), 2)
                if delta_dep:
                    tgt.depth = round(min(next_p.thickness_z, tgt.depth + float(delta_dep.group(1))), 2)
                    tgt.through = tgt.depth >= next_p.thickness_z - 0.3
                if delta_dia and tgt.type in ("hole", "boss"):
                    tgt.diameter = round((tgt.diameter or 10.0) + float(delta_dia.group(1)), 2)
                next_p, _ = _sanitize_ai_part(next_p)
                next_p = _sync_sketches_with_features(next_p)
                next_p = _infer_has_body(next_p)
                return TextToCADResponse(
                    used_live_ai=False,
                    provider_label="离线自然语言解析引擎",
                    part=next_p,
                    summary=f"已调整 {tgt.name} 参数",
                    parsed_steps=[f"{tgt.name} → ({tgt.x:g},{tgt.y:g}) 深{tgt.depth:g}"],
                )

    dim_m = re.search(r"(\d+(?:\.\d+)?)\s*[xX×\*]\s*(\d+(?:\.\d+)?)(?:\s*[xX×\*厚]\s*(\d+(?:\.\d+)?))?", prompt)
    thick_m = re.search(r"(?:厚|厚度)\s*(\d+(?:\.\d+)?)", prompt)
    face_m = re.search(r"(?:飞面|铣面|洗下去|铣下去|平顶)\s*(\d+(?:\.\d+)?)", prompt)
    r_m = re.search(r"[Rr]\s*(\d+(?:\.\d+)?)", prompt)
    # 兼容 “30毫米直径 / 直径30 / Ø30 / 30mm孔” 等所有口语顺序
    dia_m = (
        re.search(r"(?:直径|孔径|螺旋镗|镗孔|镗|钻|Ø|ø)\s*[ØøDd]?\s*(\d+(?:\.\d+)?)", prompt)
        or re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*(?:的)?(?:直径|孔径|大孔|盲孔|通孔|圆孔)", prompt)
    )
    depth_m = (
        re.search(r"(?:深|深度|挖深|扎深)\s*(\d+(?:\.\d+)?)", prompt)
        or re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*(?:的)?(?:深|深度)", prompt)
    )
    txt_m = re.search(r"(?:刻字|刻上|雕刻文字|刻)\s*[「『'\"“]?([A-Za-z0-9\u4e00-\u9fff\-_.#]+)[」』'\"”]?", prompt)

    # 识别孔数量（两个/2个/三个/3个/四个/4个）
    cn_num = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}
    cnt_m = re.search(r"([一两二三四五六]|\d+)\s*个?\s*(?:直径|深|盲|通|圆|安装|定位|螺旋|大|小)?\s*孔", prompt)
    hole_count = 1
    if "四角" in prompt:
        hole_count = 4
    elif cnt_m:
        raw_c = cnt_m.group(1)
        hole_count = cn_num.get(raw_c, int(raw_c) if raw_c.isdigit() else 1)
        hole_count = max(1, min(8, hole_count))

    lx = float(dim_m.group(1)) if dim_m else (current_part.length_x if current_part else 120.0)
    ly = float(dim_m.group(2)) if dim_m else (current_part.width_y if current_part else 80.0)
    lz = float(dim_m.group(3)) if (dim_m and dim_m.group(3)) else (float(thick_m.group(1)) if thick_m else (current_part.thickness_z if current_part else 20.0))
    top_al = float(face_m.group(1)) if face_m else (current_part.stock_top_allowance if current_part else 1.0)
    corner_r = float(r_m.group(1)) if r_m else 4.0

    is_round = any(k in prompt for k in ("圆盘", "法兰", "圆棒", "圆形"))
    p_upper = prompt.upper()
    if "304" in prompt or "不锈钢" in prompt:
        mat_id = "ss_304"
    elif "铸铁" in prompt or "HT250" in p_upper:
        mat_id = "cast_iron"
    elif "7075" in prompt or "航空铝" in prompt:
        mat_id = "al_7075"
    elif "铝" in prompt or "6061" in prompt:
        mat_id = "al_6061"
    elif "铜" in prompt or "H59" in p_upper:
        mat_id = "brass_h59"
    elif "45" in prompt:
        mat_id = "steel_45"
    elif "塑料" in prompt or "POM" in p_upper or "赛钢" in prompt:
        mat_id = "pom"
    else:
        mat_id = current_part.material_id if current_part else "a3_steel"

    feats: list[FeatureItem] = (
        [f.model_copy(deep=True) for f in current_part.features]
        if current_part and not dim_m
        else [FeatureItem(id="f_top", name=f"顶面飞面 {top_al:g}mm", type="top_face", x=lx / 2.0, y=ly / 2.0, length=lx, width=ly, depth=top_al)]
    )
    steps = [f"零件与毛坯尺寸：{lx:g} × {ly:g} × {lz:g} mm，顶面飞面 {top_al:g}mm"]

    # 离线贯槽解析：用户说“沿 X 轴从最左到最右 / 左右贯通/通槽”时不能只画中间一个型腔
    p_low = prompt.lower()
    span_axis = ""
    _axis_x = any(k in p_low for k in ("x轴", "x 轴", "x方向", "x 方向", "横向"))
    _axis_y = any(k in p_low for k in ("y轴", "y 轴", "y方向", "y 方向", "纵向"))
    _span_words = any(k in p_low for k in ("最左", "最右", "从左到右", "从左端到右端", "从左边到右边", "左右贯通", "左右通槽", "贯穿左右", "最上", "最下", "从上到下", "上下贯通", "上下通槽", "贯穿上下", "通槽", "贯槽", "贯穿", "贯通"))
    if _axis_x and _span_words:
        span_axis = "x"
    elif _axis_y and _span_words:
        span_axis = "y"
    slot_count_m = re.search(r"([一两二三四五六]|\d+)\s*(?:个|条|道)?\s*槽", prompt)
    slot_count = 1
    if slot_count_m:
        raw_sc = slot_count_m.group(1)
        slot_count = cn_num.get(raw_sc, int(raw_sc) if raw_sc.isdigit() else 1)
        slot_count = max(1, min(10, slot_count))
    slot_width_m = re.search(r"(?:槽宽|宽度|宽)\s*(?:为|是|=|约)?\s*(\d+(?:\.\d+)?)", prompt)

    if any(k in prompt for k in ("槽", "型腔", "挖槽")):
        p_dep = float(depth_m.group(1)) if depth_m else round(min(lz * 0.45, 8.0), 1)
        if "槽" in prompt and span_axis:
            slot_sw = float(slot_width_m.group(1)) if slot_width_m else 8.0
            spec = {
                "shape": "slot",
                "span_axis": span_axis,
                "width": slot_sw,
                "depth": p_dep,
                "pattern": {
                    "kind": "linear",
                    "count": slot_count,
                    "angle_deg": 90.0 if span_axis == "x" else 0.0,
                    "spread": True,
                    "margin": 8.0,
                },
            }
            tmp_layout = PartModel(id="_layout", length_x=lx, width_y=ly, thickness_z=lz)
            span_feats = compile_parametric_spec(spec, tmp_layout, id_prefix=f"f_nl_span_{len(feats)+1}")
            feats.extend(span_feats)
            steps.append(f"添加 {len(span_feats)} 条 {span_axis.upper()} 轴贯通槽（宽 {slot_sw:g} 深 {p_dep:g}mm，两端开口）")
        else:
            feats.append(
                FeatureItem(
                    id=f"f_nl_pocket_{len(feats)+1}",
                    name=f"型腔槽（内 R{corner_r:g} 深{p_dep:g}）",
                    type="pocket",
                    x=lx / 2.0,
                    y=ly / 2.0,
                    length=round(lx * 0.45, 1),
                    width=round(ly * 0.42, 1),
                    depth=p_dep,
                    corner_radius=corner_r,
                )
            )
            steps.append(f"添加型腔特征（深 {p_dep:g}mm，内圆角 R{corner_r:g}）")

    if dia_m or "孔" in prompt:
        hd = float(dia_m.group(1)) if dia_m else 10.0
        h_dep = float(depth_m.group(1)) if depth_m else lz
        is_through = ("通孔" in prompt or "打穿" in prompt) or (h_dep >= lz - 0.5)
        if not is_through and h_dep >= lz:
            lz = round(h_dep + 8.0, 1)
        strat = "helical_bore" if (hd > 12.5 or "螺旋" in prompt or "镗" in prompt) else "auto"
        for i in range(hole_count):
            if hole_count == 4 and "四角" in prompt:
                m_off = min(15.0, lx * 0.16, ly * 0.2)
                hx, hy = [(m_off, m_off), (lx - m_off, m_off), (m_off, ly - m_off), (lx - m_off, ly - m_off)][i]
            else:
                hx = round(lx * (i + 1) / (hole_count + 1), 1)
                hy = round(ly / 2.0, 1)
            feats.append(
                FeatureItem(
                    id=f"f_nl_h{len(feats)+1}",
                    name=f"{'通孔' if is_through else '盲孔'} H{i+1} (Ø{hd:g}×深{h_dep:g})",
                    type="hole",
                    x=hx,
                    y=hy,
                    diameter=hd,
                    depth=h_dep,
                    through=is_through,
                    hole_strategy=strat,
                )
            )
        steps.append(f"添加 {hole_count} 个 Ø{hd:g} × 深{h_dep:g}mm {'通孔' if is_through else '盲孔'}")

    if txt_m:
        engrave_str = txt_m.group(1)
        feats.append(
            FeatureItem(
                id=f"f_nl_text_{len(feats)+1}",
                name=f"刻字「{engrave_str}」",
                type="engrave_text",
                x=round(lx * 0.5, 1),
                y=round(ly * 0.16, 1),
                depth=0.25,
                engrave_text=engrave_str,
                engrave_font_size=8.0,
            )
        )
        steps.append(f"顶面雕刻文字「{engrave_str}」（深 0.25mm）")

    keep_inc = bool(current_part and not dim_m)
    if keep_inc and current_part is not None:
        # 增量兜底：先完整复制原零件（毛坯/夹具/圆角/网格/草纸都在），只覆盖本轮明确解析出的字段，
        # 绝不能再从零构造 PartModel（那会把用户已有模型“复原”掉）。
        part = current_part.model_copy(deep=True)
        part.length_x, part.width_y, part.thickness_z = lx, ly, lz
        part.features = feats
        part.material_id = mat_id
        part.stock_top_allowance = top_al
        if is_round:
            part.part_shape = "circular"
    else:
        part = PartModel(
            id=current_part.id if keep_inc and current_part else f"nl_{abs(hash(prompt + str(time.time()))) % 100000}",
            name=current_part.name if keep_inc and current_part else "大白话自定义零件",
            source="preset",
            part_shape="circular" if is_round else (current_part.part_shape if keep_inc and current_part else "rectangular"),
            length_x=lx,
            width_y=ly,
            thickness_z=lz,
            stock_shape="cylindrical" if is_round else (current_part.stock_shape if keep_inc and current_part else "rectangular"),
            stock_x=lx + 4.0,
            stock_y=ly + 4.0,
            stock_z=lz + top_al + 0.5,
            stock_diameter=(max(lx, ly) + 8.0) if is_round else None,
            stock_top_allowance=top_al,
            origin_mode="top_center",
            material_id=mat_id,
            dimensions_verified=True,
            edge_fillet=current_part.edge_fillet if keep_inc and current_part else 0.0,
            edge_chamfer=current_part.edge_chamfer if keep_inc and current_part else 0.0,
            corner_fillets=dict(current_part.corner_fillets) if keep_inc and current_part else {},
            edge_chamfers=dict(current_part.edge_chamfers) if keep_inc and current_part else {},
            sketch_entities=list(current_part.sketch_entities) if keep_inc and current_part else [],
            features=feats,
        )
    if current_part is not None:
        part, guard_notes = _guard_rebuild_against_regression(current_part, part, prompt)
        steps.extend(guard_notes)
    part, count_notes = _enrich_feature_count_from_prompt(part, prompt)
    steps.extend(count_notes)
    part, san_notes = _sanitize_ai_part(part)
    part = _sync_sketches_with_features(part)
    part = _infer_has_body(part)
    steps.extend([f"[几何校验] {n}" for n in san_notes])
    return TextToCADResponse(
        used_live_ai=False,
        provider_label="离线自然语言解析引擎",
        part=part,
        summary=f"已按描述生成 {part.length_x:g}×{part.width_y:g}×{part.thickness_z:g}mm 零件（共 {len(part.features)} 道特征）。",
        parsed_steps=steps,
    )


async def optimize_cutting_params_with_ai(
    part: PartModel,
    machine: MachineProfile,
    material: MaterialPreset,
    operations: list[OperationPlan],
    cut_aggressiveness: str,
    user_note: str,
    ai_config: Optional[AIProviderConfig],
) -> AIOptimizeParamsResponse:
    """
    AI 工艺参数深度分析与自动设定：
    将机床类型、刚性系数、主轴功率与驱动特性、冷却方式、材料牌号及每道工序当前基准参数发给大模型，
    结合新手保守原则输出每道工序最优保守 Z 下刀深 (ap)、步距 (ae)、转速 S、进给 F、顺逆铣与去接刀纹设置，
    并在后端严格做物理安全包络钳制（绝不允许 AI 幻觉输出超转速或超吃刀深度的危险参数）。
    """
    valid_ops = [op for op in operations if op.tool_number > 0]
    provider, base_url, api_key, model, _ = _resolve_effective_config(ai_config)
    style_cn = {"conservative": "保守安全(首件防断刀)", "standard": "标准车间", "performance": "高效生产"}.get(
        cut_aggressiveness, "保守安全"
    )
    cool_cn = {"flood": "水冷切削液(M08)", "mql_mist": "微量雾冷(M07)", "dry_air": "干切/吹气"}.get(
        machine.coolant_mode, "水冷"
    )

    if not valid_ops:
        return AIOptimizeParamsResponse(
            used_live_ai=False,
            provider_label="物理引擎校验",
            summary="当前没有有效匹配到刀具的工序，请先补充刀库或修复特征尺寸。",
            safety_principles=[],
            recommendations=[],
            overrides=[],
        )

    def _clamp_and_build(
        raw_items: list[dict],
        summary_txt: str,
        principles: list[str],
        live: bool,
        prov_label: str,
        raw_suggested_tools: Optional[list] = None,
    ) -> AIOptimizeParamsResponse:
        _st_sug: list[AISuggestedTool] = []
        for _s in (raw_suggested_tools or [])[:3]:
            if not isinstance(_s, dict):
                continue
            try:
                _dia = float(_s.get("diameter") or 0)
                if _dia <= 0:
                    continue
                _typ = str(_s.get("type") or "end_mill")
                if _typ not in ("end_mill", "ball_mill", "chamfer_mill", "v_bit", "drill", "face_mill"):
                    _typ = "end_mill"
                _flen = float(_s.get("flute_length") or max(6.0, round(_dia * 4, 1)))
                _stick = float(_s.get("stickout") or max(_flen + 10, 24))
                _st_sug.append(AISuggestedTool(
                    name=str(_s.get("name") or f"Ø{_dia:g} AI 建议刀").strip(),
                    type=_typ, diameter=round(_dia, 2),
                    flutes=max(1, min(8, int(_s.get("flutes") or 4))),
                    flute_length=round(_flen, 1), stickout=round(_stick, 1),
                    material=str(_s.get("material") or "硬质合金"),
                    coating=str(_s.get("coating") or "AlTiN"),
                    suitable_for_steel=bool(_s.get("suitable_for_steel", True)),
                    reason=str(_s.get("reason") or ""),
                ))
            except Exception:
                continue
        op_by_fid = {o.feature_id: o for o in valid_ops}
        recs: list[AIOpParamRecommendation] = []
        ovs: list[OperationOverride] = []
        ap_max_mult = 1.15 if cut_aggressiveness == "conservative" else 1.35

        seen_fids: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            fid = str(item.get("feature_id") or "")
            base_op = op_by_fid.get(fid)
            if not base_op or fid in seen_fids:
                continue
            seen_fids.add(fid)

            # 物理安全包络钳制：绝对禁止超出机床主轴极限或过激切深
            raw_rpm = int(float(item.get("rpm", base_op.rpm)))
            safe_rpm = int(max(machine.min_rpm, min(machine.max_rpm, round(raw_rpm / 50.0) * 50)))

            raw_ap = float(item.get("step_down", base_op.step_down))
            min_ap = 0.08 if base_op.op_type in ("engrave_text", "engrave_image") else 0.12
            max_ap = max(base_op.step_down * ap_max_mult, min_ap + 0.05)
            safe_ap = round(max(min_ap, min(max_ap, raw_ap)), 2)

            raw_ae = float(item.get("step_over", base_op.step_over))
            safe_ae = round(max(0.20, min(base_op.tool_diameter * 0.72, raw_ae)), 2)

            raw_fxy = int(float(item.get("feed_xy", base_op.feed_xy)))
            safe_fxy = int(max(40, min(base_op.feed_xy * 1.35, round(raw_fxy / 5.0) * 5)))

            raw_fz = int(float(item.get("feed_z", base_op.feed_z)))
            safe_fz = int(max(20, min(max(base_op.feed_z * 1.25, safe_fxy * 0.45), round(raw_fz / 5.0) * 5)))

            raw_dir = str(item.get("cut_direction") or "auto")
            safe_dir = raw_dir if raw_dir in ("auto", "climb", "conventional") else "auto"
            anti_wm = bool(item.get("anti_witness_mark", base_op.anti_witness_mark))
            spring_p = bool(item.get("spring_pass", base_op.spring_pass))
            reason = str(item.get("reason") or f"按 {material.code} + {machine.short_name} 物理刚性保守设定 Z 下刀 {safe_ap}mm。")

            recs.append(
                AIOpParamRecommendation(
                    feature_id=fid,
                    feature_name=base_op.feature_name,
                    op_label=base_op.op_label,
                    tool_name=f"T{base_op.tool_number:02d} {base_op.tool_name}",
                    rpm=safe_rpm,
                    feed_xy=safe_fxy,
                    feed_z=safe_fz,
                    step_down=safe_ap,
                    step_over=safe_ae,
                    cut_direction=safe_dir,  # type: ignore[arg-type]
                    anti_witness_mark=anti_wm,
                    spring_pass=spring_p,
                    reason=reason,
                )
            )
            _extra_ov = {}
            _slot_st = str(item.get("slot_strategy") or "")
            if _slot_st in ("auto", "trochoidal", "linear_ramp"):
                _extra_ov["slot_strategy"] = _slot_st
            _hole_st = str(item.get("hole_strategy") or "")
            if _hole_st in ("auto", "peck_drill", "helical_bore"):
                _extra_ov["hole_strategy"] = _hole_st
            _tool_id = str(item.get("tool_id") or "").strip()
            if _tool_id:
                _extra_ov["tool_id"] = _tool_id
            ovs.append(
                OperationOverride(
                    feature_id=fid,
                    rpm=safe_rpm,
                    feed_xy=safe_fxy,
                    feed_z=safe_fz,
                    step_down=safe_ap,
                    step_over=safe_ae,
                    cut_direction=safe_dir,  # type: ignore[arg-type]
                    anti_witness_mark=anti_wm,
                    spring_pass=spring_p,
                    **_extra_ov,
                )
            )

        # 补齐 AI 遗漏的工序（使用物理安全基准）
        for base_op in valid_ops:
            if base_op.feature_id in seen_fids:
                continue
            recs.append(
                AIOpParamRecommendation(
                    feature_id=base_op.feature_id,
                    feature_name=base_op.feature_name,
                    op_label=base_op.op_label,
                    tool_name=f"T{base_op.tool_number:02d} {base_op.tool_name}",
                    rpm=base_op.rpm,
                    feed_xy=base_op.feed_xy,
                    feed_z=base_op.feed_z,
                    step_down=base_op.step_down,
                    step_over=base_op.step_over,
                    cut_direction="auto",
                    anti_witness_mark=base_op.anti_witness_mark,
                    spring_pass=base_op.spring_pass,
                    reason=base_op.param_recommendation or "采用物理模型安全保守基准参数。",
                )
            )
            ovs.append(
                OperationOverride(
                    feature_id=base_op.feature_id,
                    rpm=base_op.rpm,
                    feed_xy=base_op.feed_xy,
                    feed_z=base_op.feed_z,
                    step_down=base_op.step_down,
                    step_over=base_op.step_over,
                )
            )

        # 确定性补刀建议：若工序有「近满刀切槽」警告且 AI 没给 suggested_tools → 自动算出合适的细一点立铣刀
        if not _st_sug:
            for _o in valid_ops:
                if any("近满刀" in _m for _m in _o.messages):
                    _feat = next((f for f in part.features if f.id == _o.feature_id), None)
                    if _feat is not None and getattr(_feat, "type", "") == "slot" and _feat.width:
                        _w = float(_feat.width)
                        _d = round(_w * 0.72, 1)
                        if _d >= 0.5:
                            _st_sug.append(AISuggestedTool(
                                name=f"Ø{_d:g} 4刃钢用立铣刀", type="end_mill", diameter=_d, flutes=4,
                                flute_length=round(max(6.0, _d * 4), 1), stickout=24.0,
                                material="硬质合金", coating="AlTiN", suitable_for_steel=True,
                                reason=f"槽宽 {_w:g}mm → Ø{_d:g} 只占 {_d / _w * 100:.0f}%，换它就能走摆线铣槽",
                            ))
                        break
        return AIOptimizeParamsResponse(
            used_live_ai=live,
            provider_label=prov_label,
            summary=summary_txt,
            safety_principles=principles,
            recommendations=recs,
            overrides=ovs,
            suggested_tools=_st_sug,
        )

    if api_key or provider == "ollama":
        system_prompt = (
            "你是拥有 20 年车间实战经验的三轴 CNC 工艺专家（精通三菱 M60/M70 无刀库立加与 FluidNC 750W 伺服桌面机）。\n"
            "请根据用户当前的【机床刚性/主轴功率与驱动类型/冷却方式】、【工件材料】和【每道工序所用刀具与特征】，"
            "给出稳妥、保守、绝不断刀不闷车的专业切削参数（尤其是每次 Z 下刀深度 step_down、径向步距 step_over、转速 rpm、平面进给 feed_xy、Z下刀进给 feed_z、顺/逆铣方向及去接刀纹/光刀策略）。\n"
            "原则：\n"
            "0. 先看上下文 material 的标准切削数据：vc_range_text 线速 / fz_range_text 每齿进给 / recommended_flutes 刃数 / recommended_tool 推荐刀 / ap_ratio / ae_ratio；推荐的 rpm 须按 rpm=1000×Vc÷(π×D) 从标准线速算出，step_down/step_over 不得超出标准比例，再按 machine.category（industrial 工业机 / desktop 桌面机）+ spindle_kw + rigidity_factor 做保守修正。\n"
            "   · 若 warnings 属「选刀/策略」问题（如近满刀切槽），请在顶层加 suggested_tools：{\"name\":\"Ø3 4刃钢用立铣刀\",\"type\":\"end_mill\",\"diameter\":3.0,\"flutes\":4,\"flute_length\":12,\"stickout\":24,\"coating\":\"AlTiN\",\"suitable_for_steel\":true,\"reason\":\"槽宽4.2→Ø3可走摆线铣槽\"}（前端会有「一键添加」按钮，加上后该槽自动改走摆线铣槽）。\n"
            "   · item 里也可带策略/选刀字段：slot_strategy（auto|trochoidal|linear_ramp）、hole_strategy（auto|peck_drill|helical_bore）、tool_id（ctx.tools 里的 id，换用库里已有刀）→ 会自动变成 overrides 应用。\n"
            "   · operations[].warnings 是系统对这道工序的提醒（如近满刀切槽 Ø4 / 槽宽4.2）—— 若警告属「选刀/策略」问题（换小刀、改摆线铣槽），参数改不动它：请在 summary 或该条 reason 里直接给中文建议，别只改数值。\n"
            "1. 首件与新手优先保守：飞面大刀盘切钢 Z 下刀应 ≤ 0.40~0.50mm；750W 伺服切 A3 钢 Ø6 立铣刀 Z 下刀 ≤ 0.18~0.25mm；304 不锈钢严禁干切且严禁每齿进给过低蹭刃硬化。\n"
            "2. 严格返回 JSON 对象（json_object 模式）：\n"
            "{\n"
            '  "summary": "2句大白话总评这套机床+材料组合的加工风险点与核心策略",\n'
            '  "safety_principles": ["要点1：Z下刀策略...", "要点2：冷却排屑...", "要点3：防接刀纹与首件试切倍率..."],\n'
            '  "items": [\n'
            '    {"feature_id":"...", "rpm": 3200, "feed_xy": 280, "feed_z": 70, "step_down": 0.25, "step_over": 1.6, "cut_direction": "climb|conventional|auto", "anti_witness_mark": true, "spring_pass": true, "reason": "简明说明为何这样设Z深与进给"}\n'
            "  ],\n"
            '  "suggested_tools": [{"name":"Ø3 4刃钢用立铣刀","type":"end_mill","diameter":3.0,"flutes":4,"flute_length":12,"stickout":24,"coating":"AlTiN","suitable_for_steel":true,"reason":"槽宽4.2mm→Ø3 只占71%，可走摆线铣槽"}]\n'
            "}"
        )
        ctx = {
            "cut_style": style_cn,
            "user_note": user_note or "请按我的机床刚性和材料给出偏保守、稳定可靠的切削参数和每次 Z 轴吃刀深度。",
            "machine": {
                "name": machine.name,
                "category": machine.category,
                "controller": machine.controller,
                "spindle_kw": machine.spindle_kw,
                "spindle_type": machine.spindle_type,
                "min_rpm": machine.min_rpm,
                "max_rpm": machine.max_rpm,
                "rigidity_factor": machine.rigidity_factor,
                "coolant_mode": cool_cn,
                "has_atc": machine.has_atc,
                "has_flood_coolant": machine.has_flood_coolant,
            },
            "material": {**_material_std_ctx(material), "coolant_advice": material.coolant_advice},
            "operations": [
                {
                    "feature_id": o.feature_id,
                    "feature_name": o.feature_name,
                    "op_type": o.op_type,
                    "op_label": o.op_label,
                    "status": o.status,
                    "warnings": list(o.messages[:3]),
                    "tool_name": o.tool_name,
                    "tool_diameter": o.tool_diameter,
                    "tool_number": o.tool_number,
                    "flute_length": o.flute_length,
                    "stickout": o.stickout,
                    "shank_diameter": o.shank_diameter,
                    "baseline_rpm": o.rpm,
                    "baseline_spindle_direction": o.spindle_direction,
                    "baseline_feed_xy": o.feed_xy,
                    "baseline_feed_z": o.feed_z,
                    "baseline_feed_finish": o.feed_finish,
                    "baseline_feed_ramp": o.feed_ramp,
                    "baseline_ramp_angle_deg": o.ramp_angle_deg,
                    "baseline_corner_decel_pct": o.corner_decel_pct,
                    "baseline_step_down": o.step_down,
                    "baseline_step_over": o.step_over,
                    "baseline_vc_m_min": o.vc_m_min,
                    "baseline_fz_mm": o.fz_mm,
                    "baseline_torque_nm": o.torque_nm,
                    "baseline_load_pct": o.load_percent,
                    "baseline_estimated_seconds": o.estimated_seconds,
                    "baseline_coolant": o.coolant,
                    "baseline_coolant_mode": o.coolant_mode,
                    "baseline_cut_direction": o.cut_direction_used,
                    "baseline_anti_witness_mark": o.anti_witness_mark,
                    "baseline_spring_pass": o.spring_pass,
                    "baseline_overshoot_mm": o.overshoot_mm,
                    "baseline_drill_mode": o.drill_mode,
                    "baseline_peck_q": o.peck_q,
                    "baseline_thread_spec": o.thread_spec,
                    "baseline_thread_pitch": o.thread_pitch,
                }
                for o in valid_ops
            ],
            "tools": [
                {"id": o.tool_id, "t": o.tool_number, "name": o.tool_name, "diameter": o.tool_diameter,
                 "flute_length": o.flute_length, "stickout": o.stickout,
                 "shank_diameter": o.shank_diameter}
                for o in {o.tool_number: o for o in valid_ops}.values()
            ],
            "total_estimated_seconds": round(sum(o.estimated_seconds for o in valid_ops), 1),
        }
        payload = {
            "model": model,
            "temperature": 0.15,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)},
            ],
            "max_tokens": 3072,
        }
        if provider == "deepseek":
            payload["reasoning_effort"] = _reasoning_effort_for(ai_config)

        try:
            resp = await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=50.0, max_retries=2)
            if resp.status_code == 200:
                data = resp.json()
                actual_model = data.get("model", model)
                parsed = _extract_json_block(data["choices"][0]["message"]["content"])
                return _clamp_and_build(
                    raw_items=parsed.get("items") or [],
                    summary_txt=str(parsed.get("summary") or f"已由 {actual_model} 结合 {machine.short_name} 与 {material.name} 制定保守切削参数方案。"),
                    principles=[str(x) for x in (parsed.get("safety_principles") or [])][:5],
                    live=True,
                    prov_label=f"{provider.upper()} · {actual_model}",
                    raw_suggested_tools=(parsed.get("suggested_tools") if isinstance(parsed, dict) else None),
                )
        except Exception:
            pass

    # 离线物理兜底方案（更偏保守的 Z 下刀 + 防振刀精修光刀）
    offline_items = []
    for o in valid_ops:
        ap_safe = round(max(0.12, o.step_down * 0.85), 2)
        f_safe = max(45, int(round(o.feed_xy * 0.90 / 5.0) * 5))
        fz_safe = max(25, int(round(o.feed_z * 0.88 / 5.0) * 5))
        offline_items.append(
            {
                "feature_id": o.feature_id,
                "rpm": o.rpm,
                "feed_xy": f_safe,
                "feed_z": fz_safe,
                "step_down": ap_safe,
                "step_over": o.step_over,
                "cut_direction": "conventional" if machine.category == "desktop" else "climb",
                "anti_witness_mark": True,
                "spring_pass": o.op_type in ("pocket_adaptive", "slot_trochoidal", "contour_finish"),
                "reason": f"按 {machine.short_name}（刚性 {machine.rigidity_factor:.2f} / {machine.spindle_kw}kW）切 {material.code}，Z 每次下刀压至 {ap_safe}mm 并开启侧壁光刀防弹刀。",
            }
        )
    return _clamp_and_build(
        raw_items=offline_items,
        summary_txt=f"已根据 {machine.short_name}（{machine.spindle_kw}kW · 刚性 {machine.rigidity_factor:.2f} · {cool_cn}）与 {material.name} 生成偏保守首件参数方案（Z 下刀再降 15%，开启精修光刀）。",
        principles=[
            "飞面全程在毛坯外 6mm 空气区下 Z，再平推咬入 + U 形圆弧转行 + 末层薄精修光面。",
            "型腔/大孔全部螺旋斜坡下刀，无实心直扎，单层 Z 吃刀保守控制在安全扭矩内。",
            "首件试切建议机床进给倍率打到 40%~50%，听声音稳后再逐步拉到 100%。",
        ],
        live=False,
        prov_label="本地物理保守配参引擎",
    )


def _reflect_pt_2d(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> list[float]:
    dx = bx - ax
    dy = by - ay
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return [round(px, 2), round(py, 2)]
    nx = -dy / length
    ny = dx / length
    dist = (px - ax) * nx + (py - ay) * ny
    return [round(px - 2.0 * dist * nx, 2), round(py - 2.0 * dist * ny, 2)]


def _rotate_pt_2d(px: float, py: float, cx: float, cy: float, rad: float) -> list[float]:
    c = math.cos(rad)
    s = math.sin(rad)
    rx = px - cx
    ry = py - cy
    return [round(cx + rx * c - ry * s, 2), round(cy + rx * s + ry * c, 2)]


def _entity_to_cut_feature(ent: SketchEntity, lx: float, ly: float, lz: float, depth: float, through: bool, corner_r: float, fid: str) -> Optional[FeatureItem]:
    if ent.kind in ("centerline", "line"):
        return None
    if ent.kind == "circle" and ent.diameter:
        dep = lz if through else min(lz, max(0.5, depth))
        is_th = through or dep >= lz - 0.2
        return FeatureItem(
            id=fid,
            name=f"AI{'通孔' if is_th else '盲孔'} Ø{ent.diameter:g}×{dep:g}",
            type="hole",
            x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
            y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
            diameter=round(ent.diameter, 2),
            depth=round(dep, 2),
            through=is_th,
            hole_strategy="helical_bore" if ent.diameter > 12.0 else "auto",
            notes="由 AI 草图工具自动拉伸切除",
        )
    if ent.kind in ("rect", "slot") and ent.width and ent.height:
        dep = min(lz, max(0.5, depth))
        if ent.kind == "slot":
            sl = max(ent.width, ent.height)
            sw = min(ent.width, ent.height)
            return FeatureItem(
                id=fid,
                name=f"AI直槽 {sl:g}×{sw:g} 深{dep:g}",
                type="slot",
                x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
                y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
                length=round(sl, 2),
                width=round(sw, 2),
                depth=round(dep, 2),
                through=dep >= lz - 0.2,
                corner_radius=round(sw / 2.0, 2),
                anti_witness_mark=True,
                notes="由 AI 草图工具自动拉伸切除",
            )
        rc = max(0.0, ent.corner_radius if ent.corner_radius > 0 else corner_r)
        return FeatureItem(
            id=fid,
            name=f"AI型腔 {ent.width:g}×{ent.height:g} 深{dep:g}",
            type="pocket",
            x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
            y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
            length=round(ent.width, 2),
            width=round(ent.height, 2),
            depth=round(dep, 2),
            through=dep >= lz - 0.2,
            corner_radius=round(rc, 2),
            anti_witness_mark=True,
            notes="由 AI 草图工具自动拉伸切除",
        )
    if ent.kind == "polygon" and len(ent.points) >= 3:
        xs = [p[0] for p in ent.points]
        ys = [p[1] for p in ent.points]
        dep = min(lz, max(0.5, depth))
        return FeatureItem(
            id=fid,
            name=f"AI多边形型腔 深{dep:g}",
            type="pocket",
            x=round((min(xs) + max(xs)) / 2.0, 2),
            y=round((min(ys) + max(ys)) / 2.0, 2),
            length=round(max(4.0, max(xs) - min(xs)), 2),
            width=round(max(4.0, max(ys) - min(ys)), 2),
            depth=round(dep, 2),
            through=dep >= lz - 0.2,
            corner_radius=round(corner_r, 2),
            polygon_points=ent.points,
            anti_witness_mark=True,
            notes="由 AI 多边形草图拉伸切除",
        )
    return None


def _entity_to_boss_feature(ent: SketchEntity, lx: float, ly: float, height: float, fid: str) -> Optional[FeatureItem]:
    if ent.kind in ("centerline", "line"):
        return None
    h = max(0.5, height)
    if ent.kind == "circle" and ent.diameter:
        return FeatureItem(
            id=fid,
            name=f"AI圆柱凸台 Ø{ent.diameter:g}×高{h:g}",
            type="boss",
            boss_shape="circle",
            x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
            y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
            diameter=round(ent.diameter, 2),
            depth=round(h, 2),
            notes="由 AI 草图向上拉伸凸台",
        )
    if ent.kind in ("rect", "slot") and ent.width and ent.height:
        return FeatureItem(
            id=fid,
            name=f"AI矩形凸台 {ent.width:g}×{ent.height:g}×高{h:g}",
            type="boss",
            boss_shape="rect",
            x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
            y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
            length=round(ent.width, 2),
            width=round(ent.height, 2),
            depth=round(h, 2),
            corner_radius=round(ent.corner_radius, 2),
            notes="由 AI 草图向上拉伸凸台",
        )
    if ent.kind == "polygon" and len(ent.points) >= 3:
        xs = [p[0] for p in ent.points]
        ys = [p[1] for p in ent.points]
        return FeatureItem(
            id=fid,
            name=f"AI异形凸台 高{h:g}",
            type="boss",
            boss_shape="polygon",
            x=round((min(xs) + max(xs)) / 2.0, 2),
            y=round((min(ys) + max(ys)) / 2.0, 2),
            length=round(max(4.0, max(xs) - min(xs)), 2),
            width=round(max(4.0, max(ys) - min(ys)), 2),
            depth=round(h, 2),
            polygon_points=ent.points,
            notes="由 AI 多边形草图拉伸凸台",
        )
    return None


def _execute_sketch_ops(
    part: PartModel,
    ops: list[dict],
    selected_sketch_ids: list[str],
) -> tuple[PartModel, list[str], bool]:
    """精确 CAD 2D 草图工具执行器：把结构化 sketch_ops 流水线确定性落地为精确几何与 3D 特征。"""
    next_sk = [e.model_copy(deep=True) for e in part.sketch_entities]
    next_ft = [f.model_copy(deep=True) for f in part.features]
    lx, ly, lz = part.length_x, part.width_y, part.thickness_z
    has_body = part.has_body
    has_stock = part.has_stock
    edge_fillet = part.edge_fillet
    edge_chamfer = part.edge_chamfer
    corner_fillets = dict(part.corner_fillets or {})
    edge_chamfers = dict(part.edge_chamfers or {})
    part_shape = part.part_shape
    outline_points = [list(pt) for pt in part.outline_points]
    body_update: dict = {}

    actions: list[str] = []
    did_extrude = False
    last_created_ids: list[str] = []
    ts = int(time.time() * 100) % 100000

    def next_uid(prefix: str) -> str:
        nonlocal ts
        ts += 1
        return f"{prefix}_{ts}"

    def resolve_source_entities(spec: object) -> list[SketchEntity]:
        if isinstance(spec, list) and spec:
            id_set = set(str(x) for x in spec)
            return [e for e in next_sk if e.id in id_set]
        if spec == "last" and last_created_ids:
            id_set = set(last_created_ids)
            return [e for e in next_sk if e.id in id_set]
        if spec == "selected" and selected_sketch_ids:
            id_set = set(selected_sketch_ids)
            return [e for e in next_sk if e.id in id_set]
        if spec == "all":
            return [e for e in next_sk if e.kind not in ("centerline", "line")]
        # 默认优先选用户高亮的图元，其次最近新建的非构造图元
        if selected_sketch_ids:
            picked = [e for e in next_sk if e.id in selected_sketch_ids and e.kind not in ("centerline",)]
            if picked:
                return picked
        if last_created_ids:
            picked = [e for e in next_sk if e.id in last_created_ids and e.kind not in ("centerline", "line")]
            if picked:
                return picked
        closable = [e for e in next_sk if e.kind not in ("centerline", "line")]
        return closable[-1:] if closable else []

    for raw_op in ops:
        if not isinstance(raw_op, dict):
            continue
        op_name = str(raw_op.get("op") or raw_op.get("tool") or "").strip().lower()

        if op_name == "add_centerlines":
            mode = str(raw_op.get("mode", "cross"))
            added_cl: list[str] = []
            if mode in ("cross", "vertical"):
                xv = round(float(raw_op.get("x", lx / 2.0)), 2)
                eid = next_uid("sk_cl_v")
                next_sk.append(SketchEntity(id=eid, kind="centerline", construction=True, x1=xv, y1=-6.0, x2=xv, y2=round(ly + 6.0, 2), label=f"竖直中心线 X={xv:g}"))
                added_cl.append(eid)
            if mode in ("cross", "horizontal"):
                yh = round(float(raw_op.get("y", ly / 2.0)), 2)
                eid = next_uid("sk_cl_h")
                next_sk.append(SketchEntity(id=eid, kind="centerline", construction=True, x1=-6.0, y1=yh, x2=round(lx + 6.0, 2), y2=yh, label=f"水平中心线 Y={yh:g}"))
                added_cl.append(eid)
            if mode == "custom" and raw_op.get("x1") is not None:
                eid = next_uid("sk_cl_c")
                next_sk.append(SketchEntity(
                    id=eid, kind="centerline", construction=True,
                    x1=float(raw_op["x1"]), y1=float(raw_op["y1"]),
                    x2=float(raw_op["x2"]), y2=float(raw_op["y2"]),
                    label=str(raw_op.get("label") or "自定义中心线"),
                ))
                added_cl.append(eid)
            if added_cl:
                last_created_ids = added_cl
                actions.append("添加中心线（构造参考线）")

        elif op_name == "add_line":
            x1 = float(raw_op.get("x1", 0))
            y1 = float(raw_op.get("y1", 0))
            x2 = float(raw_op.get("x2", lx))
            y2 = float(raw_op.get("y2", ly))
            is_cl = bool(raw_op.get("construction", False))
            eid = next_uid("sk_ln")
            next_sk.append(SketchEntity(
                id=eid, kind="centerline" if is_cl else "line", construction=is_cl,
                x1=round(x1, 2), y1=round(y1, 2), x2=round(x2, 2), y2=round(y2, 2),
                label=str(raw_op.get("label") or f"直线 L={round(math.hypot(x2 - x1, y2 - y1), 1)}"),
            ))
            last_created_ids = [eid]
            actions.append(f"绘制直线 ({x1:g},{y1:g})→({x2:g},{y2:g})")

        elif op_name == "add_rect":
            w = max(2.0, float(raw_op.get("width", 40.0)))
            h = max(2.0, float(raw_op.get("height", 30.0)))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            rc = max(0.0, float(raw_op.get("corner_radius", 0.0)))
            eid = next_uid("sk_rect")
            next_sk.append(SketchEntity(
                id=eid, kind="rect", cx=round(cx, 2), cy=round(cy, 2),
                width=round(w, 2), height=round(h, 2), corner_radius=round(rc, 2),
                label=f"矩形 {w:g}×{h:g}" + (f" R{rc:g}" if rc > 0 else ""),
            ))
            last_created_ids = [eid]
            actions.append(f"绘制矩形 {w:g}×{h:g}mm")

        elif op_name == "add_circle":
            d = max(1.0, float(raw_op.get("diameter", 10.0)))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            eid = next_uid("sk_cir")
            next_sk.append(SketchEntity(
                id=eid, kind="circle", cx=round(cx, 2), cy=round(cy, 2), diameter=round(d, 2),
                label=f"圆 Ø{d:g}",
            ))
            last_created_ids = [eid]
            actions.append(f"绘制圆 Ø{d:g}mm @({cx:g},{cy:g})")

        elif op_name == "add_slot":
            w = max(4.0, float(raw_op.get("width", raw_op.get("length", 40.0))))
            h = max(2.0, float(raw_op.get("height", 10.0)))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            eid = next_uid("sk_slot")
            next_sk.append(SketchEntity(
                id=eid, kind="slot", cx=round(cx, 2), cy=round(cy, 2),
                width=round(w, 2), height=round(h, 2), corner_radius=round(min(w, h) / 2.0, 2),
                label=f"直槽 {w:g}×{h:g}",
            ))
            last_created_ids = [eid]
            actions.append(f"绘制直槽 {w:g}×{h:g}mm")

        elif op_name == "add_regular_polygon":
            sides = max(3, min(24, int(raw_op.get("sides", 6))))
            rad = max(2.0, float(raw_op.get("radius", 12.0)))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            rot = float(raw_op.get("rotation_deg", 0.0))
            pts = [
                [round(cx + math.cos(math.radians(rot) + i * 2 * math.pi / sides) * rad, 2),
                 round(cy + math.sin(math.radians(rot) + i * 2 * math.pi / sides) * rad, 2)]
                for i in range(sides)
            ]
            eid = next_uid("sk_rpoly")
            next_sk.append(SketchEntity(id=eid, kind="polygon", points=pts, label=f"正{sides}边形 R{rad:g}"))
            last_created_ids = [eid]
            actions.append(f"绘制正{sides}边形 (外接半径 {rad:g}mm)")

        elif op_name == "add_polygon":
            pts = [
                [round(float(p[0]), 2), round(float(p[1]), 2)]
                for p in (raw_op.get("points") or [])
                if isinstance(p, (list, tuple)) and len(p) >= 2
            ]
            if len(pts) >= 3:
                eid = next_uid("sk_poly")
                next_sk.append(SketchEntity(id=eid, kind="polygon", points=pts, label=f"多边形 ({len(pts)}点)"))
                last_created_ids = [eid]
                actions.append(f"绘制 {len(pts)} 点多边形")

        elif op_name == "mirror":
            srcs = resolve_source_entities(raw_op.get("source_ids"))
            axis_spec = str(raw_op.get("axis", "vertical_center"))
            ax, ay, bx, by = lx / 2.0, 0.0, lx / 2.0, ly
            axis_label = f"竖直中心线 X={lx / 2.0:g}"
            if axis_spec == "horizontal_center":
                ax, ay, bx, by = 0.0, ly / 2.0, lx, ly / 2.0
                axis_label = f"水平中心线 Y={ly / 2.0:g}"
            elif axis_spec == "custom" and raw_op.get("x1") is not None:
                ax, ay = float(raw_op["x1"]), float(raw_op["y1"])
                bx, by = float(raw_op["x2"]), float(raw_op["y2"])
                axis_label = "指定对称轴"
            elif axis_spec not in ("vertical_center", "horizontal_center"):
                cl_match = next(
                    (e for e in next_sk if e.id == axis_spec and e.x1 is not None and e.x2 is not None),
                    None,
                )
                if cl_match:
                    ax, ay, bx, by = cl_match.x1, cl_match.y1 or 0.0, cl_match.x2, cl_match.y2 or 0.0
                    axis_label = cl_match.label or "中心线"

            mir_ids: list[str] = []
            for ent in srcs:
                copy = ent.model_copy(deep=True)
                copy.id = next_uid("sk_mir")
                copy.linked_feature_id = None
                copy.label = f"{ent.label or ent.kind} (镜像)"
                if ent.kind in ("line", "centerline") and ent.x1 is not None and ent.x2 is not None:
                    p1 = _reflect_pt_2d(ent.x1, ent.y1 or 0.0, ax, ay, bx, by)
                    p2 = _reflect_pt_2d(ent.x2, ent.y2 or 0.0, ax, ay, bx, by)
                    copy.x1, copy.y1 = p1[0], p1[1]
                    copy.x2, copy.y2 = p2[0], p2[1]
                elif ent.kind == "polygon" and ent.points:
                    copy.points = [_reflect_pt_2d(p[0], p[1], ax, ay, bx, by) for p in ent.points]
                elif ent.cx is not None and ent.cy is not None:
                    rp = _reflect_pt_2d(ent.cx, ent.cy, ax, ay, bx, by)
                    copy.cx, copy.cy = rp[0], rp[1]
                next_sk.append(copy)
                mir_ids.append(copy.id)
            if mir_ids:
                last_created_ids = [e.id for e in srcs] + mir_ids
                actions.append(f"沿{axis_label}镜像生成 {len(mir_ids)} 个对称图元")

        elif op_name == "rect_pattern":
            nx = max(1, min(12, int(raw_op.get("nx", 2))))
            ny = max(1, min(12, int(raw_op.get("ny", 2))))
            dx = float(raw_op.get("dx", 40.0))
            dy = float(raw_op.get("dy", 30.0))
            pat_ids: list[str] = []

            if raw_op.get("diameter") is not None or not resolve_source_entities(raw_op.get("source_ids")):
                # 直接从参数按零件中心居中布阵
                d_val = float(raw_op.get("diameter", 10.0))
                cx0 = float(raw_op.get("cx", lx / 2.0))
                cy0 = float(raw_op.get("cy", ly / 2.0))
                x_off0 = cx0 - ((nx - 1) * dx) / 2.0
                y_off0 = cy0 - ((ny - 1) * dy) / 2.0
                for ix in range(nx):
                    for iy in range(ny):
                        eid = next_uid("sk_rp")
                        next_sk.append(SketchEntity(
                            id=eid, kind="circle",
                            cx=round(x_off0 + ix * dx, 2), cy=round(y_off0 + iy * dy, 2),
                            diameter=round(d_val, 2), label=f"阵列圆 Ø{d_val:g}",
                        ))
                        pat_ids.append(eid)
            else:
                srcs = resolve_source_entities(raw_op.get("source_ids"))
                sym = bool(raw_op.get("symmetric", False))
                xs0 = -((nx - 1) // 2) if sym else 0
                ys0 = -((ny - 1) // 2) if sym else 0
                for ix in range(nx):
                    for iy in range(ny):
                        kx, ky = xs0 + ix, ys0 + iy
                        if kx == 0 and ky == 0:
                            continue
                        for ent in srcs:
                            c = ent.model_copy(deep=True)
                            c.id = next_uid("sk_rp")
                            c.linked_feature_id = None
                            if c.cx is not None and c.cy is not None:
                                c.cx = round(c.cx + kx * dx, 2)
                                c.cy = round(c.cy + ky * dy, 2)
                            elif c.x1 is not None and c.x2 is not None:
                                c.x1 = round(c.x1 + kx * dx, 2)
                                c.y1 = round((c.y1 or 0) + ky * dy, 2)
                                c.x2 = round(c.x2 + kx * dx, 2)
                                c.y2 = round((c.y2 or 0) + ky * dy, 2)
                            elif c.points:
                                c.points = [[round(p[0] + kx * dx, 2), round(p[1] + ky * dy, 2)] for p in c.points]
                            next_sk.append(c)
                            pat_ids.append(c.id)
            if pat_ids:
                last_created_ids = pat_ids
                actions.append(f"生成 {nx}×{ny} 矩形阵列（间距 {dx:g}×{dy:g}mm）")

        elif op_name == "circular_pattern":
            count = max(2, min(24, int(raw_op.get("count", 6))))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            total_deg = float(raw_op.get("total_angle_deg", 360.0))
            step_deg = (360.0 / count) if abs(total_deg - 360.0) < 0.5 else (total_deg / max(1, count - 1))
            start_deg = float(raw_op.get("start_angle_deg", 0.0))
            cpat_ids: list[str] = []

            if raw_op.get("pcd") is not None or raw_op.get("diameter") is not None:
                pcd = float(raw_op.get("pcd", min(lx, ly) * 0.65))
                d_val = float(raw_op.get("diameter", 8.0))
                rad_pcd = pcd / 2.0
                for k in range(count):
                    a = math.radians(start_deg + k * step_deg)
                    eid = next_uid("sk_cp")
                    next_sk.append(SketchEntity(
                        id=eid, kind="circle",
                        cx=round(cx + math.cos(a) * rad_pcd, 2),
                        cy=round(cy + math.sin(a) * rad_pcd, 2),
                        diameter=round(d_val, 2),
                        label=f"法兰孔#{k+1} Ø{d_val:g}",
                    ))
                    cpat_ids.append(eid)
                actions.append(f"围绕 ({cx:g},{cy:g}) 在分度圆 Ø{pcd:g} 上生成 {count} 个 Ø{d_val:g} 均布圆")
            else:
                srcs = resolve_source_entities(raw_op.get("source_ids"))
                if srcs:
                    cpat_ids.extend(e.id for e in srcs)
                    for k in range(1, count):
                        rad = math.radians(k * step_deg)
                        for ent in srcs:
                            c = ent.model_copy(deep=True)
                            c.id = next_uid("sk_cp")
                            c.linked_feature_id = None
                            if c.cx is not None and c.cy is not None:
                                rp = _rotate_pt_2d(c.cx, c.cy, cx, cy, rad)
                                c.cx, c.cy = rp[0], rp[1]
                            elif c.x1 is not None and c.x2 is not None:
                                p1 = _rotate_pt_2d(c.x1, c.y1 or 0.0, cx, cy, rad)
                                p2 = _rotate_pt_2d(c.x2, c.y2 or 0.0, cx, cy, rad)
                                c.x1, c.y1, c.x2, c.y2 = p1[0], p1[1], p2[0], p2[1]
                            elif c.points:
                                c.points = [_rotate_pt_2d(p[0], p[1], cx, cy, rad) for p in c.points]
                            next_sk.append(c)
                            cpat_ids.append(c.id)
                    actions.append(f"围绕 ({cx:g},{cy:g}) 生成 {count} 份圆形均布阵列")
            if cpat_ids:
                last_created_ids = cpat_ids

        elif op_name == "offset":
            dist = float(raw_op.get("distance", -8.0))
            target = str(raw_op.get("target", "selected"))
            off_ids: list[str] = []
            if target == "outer_boundary" or not resolve_source_entities(raw_op.get("source_ids")):
                nw = max(4.0, round(lx + dist * 2.0, 2))
                nh = max(4.0, round(ly + dist * 2.0, 2))
                nr = max(0.0, round((edge_fillet or 4.0) + dist, 2)) if edge_fillet > 0 else float(raw_op.get("corner_radius", 4.0))
                eid = next_uid("sk_off")
                next_sk.append(SketchEntity(
                    id=eid, kind="rect", cx=round(lx / 2.0, 2), cy=round(ly / 2.0, 2),
                    width=nw, height=nh, corner_radius=round(nr, 2),
                    label=f"外框偏移 {dist:+g} ({nw:g}×{nh:g})",
                ))
                off_ids.append(eid)
            else:
                for ent in resolve_source_entities(raw_op.get("source_ids")):
                    if ent.kind == "circle" and ent.diameter and ent.diameter + dist * 2 > 1:
                        eid = next_uid("sk_off")
                        nd = round(ent.diameter + dist * 2, 2)
                        next_sk.append(ent.model_copy(update={"id": eid, "diameter": nd, "linked_feature_id": None, "label": f"偏移圆 Ø{nd:g}"}))
                        off_ids.append(eid)
                    elif ent.kind in ("rect", "slot") and ent.width and ent.height:
                        nw = round(ent.width + dist * 2, 2)
                        nh = round(ent.height + dist * 2, 2)
                        if nw >= 2 and nh >= 2:
                            eid = next_uid("sk_off")
                            next_sk.append(ent.model_copy(update={"id": eid, "width": nw, "height": nh, "linked_feature_id": None, "label": f"偏移 {nw:g}×{nh:g}"}))
                            off_ids.append(eid)
            if off_ids:
                last_created_ids = off_ids
                actions.append(f"完成等距偏移 {dist:+g}mm")

        elif op_name in ("move", "rotate"):
            dx = float(raw_op.get("dx", 0.0))
            dy = float(raw_op.get("dy", 0.0))
            ang = float(raw_op.get("angle_deg", 0.0))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            rad = math.radians(ang)
            copy_flag = bool(raw_op.get("copy", False))
            srcs = resolve_source_entities(raw_op.get("source_ids"))
            xf_ids: list[str] = []
            for ent in srcs:
                t = ent.model_copy(deep=True)
                if copy_flag:
                    t.id = next_uid("sk_xf")
                    t.linked_feature_id = None
                if t.cx is not None and t.cy is not None:
                    rx, ry = _rotate_pt_2d(t.cx, t.cy, cx, cy, rad) if abs(rad) > 1e-5 else [t.cx, t.cy]
                    t.cx, t.cy = round(rx + dx, 2), round(ry + dy, 2)
                elif t.x1 is not None and t.x2 is not None:
                    p1 = _rotate_pt_2d(t.x1, t.y1 or 0.0, cx, cy, rad) if abs(rad) > 1e-5 else [t.x1, t.y1 or 0.0]
                    p2 = _rotate_pt_2d(t.x2, t.y2 or 0.0, cx, cy, rad) if abs(rad) > 1e-5 else [t.x2, t.y2 or 0.0]
                    t.x1, t.y1 = round(p1[0] + dx, 2), round(p1[1] + dy, 2)
                    t.x2, t.y2 = round(p2[0] + dx, 2), round(p2[1] + dy, 2)
                elif t.points:
                    pts_r = [_rotate_pt_2d(p[0], p[1], cx, cy, rad) if abs(rad) > 1e-5 else p for p in t.points]
                    t.points = [[round(p[0] + dx, 2), round(p[1] + dy, 2)] for p in pts_r]
                if copy_flag:
                    next_sk.append(t)
                else:
                    next_sk = [t if x.id == t.id else x for x in next_sk]
                xf_ids.append(t.id)
            if xf_ids:
                last_created_ids = xf_ids
                actions.append(f"{'复制并' if copy_flag else ''}平移({dx:+g},{dy:+g}) / 旋转 {ang:g}°")

        elif op_name == "extrude_cut":
            depth = float(raw_op.get("depth", 8.0))
            through = bool(raw_op.get("through", False))
            cr = float(raw_op.get("corner_radius", 4.0))
            # 默认拉伸最近创建的一批（或所有未关联特征的）闭合图元
            spec = raw_op.get("source_ids")
            if spec is None:
                targets = (
                    [e for e in next_sk if e.id in last_created_ids and e.kind not in ("centerline", "line")]
                    if last_created_ids
                    else [e for e in next_sk if e.kind not in ("centerline", "line") and not e.linked_feature_id]
                )
            else:
                targets = resolve_source_entities(spec)
            cnt = 0
            for ent in targets:
                fid = next_uid("f_sk_ai")
                feat = _entity_to_cut_feature(ent, lx, ly, lz, depth, through, cr, fid)
                if feat:
                    next_ft.append(feat)
                    ent.linked_feature_id = fid
                    cnt += 1
            if cnt > 0:
                has_body = True
                did_extrude = True
                actions.append(f"已将 {cnt} 个草图图元批量拉伸切除为 3D 加工特征")

        elif op_name == "extrude_boss":
            height = max(0.5, float(raw_op.get("height", raw_op.get("depth", 5.0))))
            targets = resolve_source_entities(raw_op.get("source_ids"))
            cnt = 0
            for ent in targets:
                fid = next_uid("f_boss_ai")
                feat = _entity_to_boss_feature(ent, lx, ly, height, fid)
                if feat:
                    next_ft.append(feat)
                    ent.linked_feature_id = fid
                    cnt += 1
            if cnt > 0:
                has_body = True
                did_extrude = True
                actions.append(f"已将 {cnt} 个草图图元拉伸凸台 (高 {height:g}mm)")

        elif op_name == "extrude_body":
            thick = max(2.0, float(raw_op.get("thickness", lz)))
            targets = resolve_source_entities(raw_op.get("source_ids"))
            if targets:
                t0 = targets[0]
                _body_done = False
                if t0.kind in ("rect", "slot") and t0.width and t0.height:
                    lx, ly, lz = max(10.0, t0.width), max(10.0, t0.height), thick
                    edge_fillet = t0.corner_radius
                    part_shape, outline_points = "rectangular", []
                    body_update = {"part_shape": "rectangular", "outline_points": [], "stock_shape": "rectangular", "stock_diameter": None}
                    _body_done = True
                elif t0.kind == "circle" and t0.diameter:
                    # 清空后空白草图：圆 → 圆形零件本体；之前只认 rect/slot，导致 has_body 仍是 false、3D 空坐标系
                    d = max(10.0, float(t0.diameter))
                    lx, ly, lz = d, d, thick
                    edge_fillet = 0.0
                    part_shape, outline_points = "circular", []
                    body_update = {
                        "part_shape": "circular", "outline_points": [], "stock_shape": "cylindrical",
                        "stock_diameter": d, "stock_x": d, "stock_y": d, "stock_z": lz,
                    }
                    _body_done = True
                elif t0.kind == "polygon" and t0.points and len(t0.points) >= 3:
                    # 任意闭合多边形 → 自由异形本体（平移到左下角为 (0,0)，保持原轮廓）
                    xs = [float(p[0]) for p in t0.points]
                    ys = [float(p[1]) for p in t0.points]
                    min_x, min_y = min(xs), min(ys)
                    lx = max(5.0, round(max(xs) - min_x, 2))
                    ly = max(5.0, round(max(ys) - min_y, 2))
                    lz = thick
                    edge_fillet = 0.0
                    part_shape = "freeform"
                    outline_points = [[round(float(p[0]) - min_x, 2), round(float(p[1]) - min_y, 2)] for p in t0.points]
                    body_update = {"part_shape": "freeform", "outline_points": outline_points, "stock_shape": "rectangular", "stock_diameter": None}
                    _body_done = True
                if _body_done:
                    next_sk = [e for e in next_sk if e.id != t0.id]
                    has_body = True
                    has_stock = True
                    did_extrude = True
                    actions.append(f"已将草图拉伸为 3D 实体 {lx:g}×{ly:g}×{lz:g}mm 及 CNC 毛坯")

        elif op_name == "set_fillet":
            r_val = max(0.0, min(min(lx, ly) * 0.35, float(raw_op.get("radius", 4.0))))
            corners = raw_op.get("corners")
            if isinstance(corners, list) and corners:
                for ck in corners:
                    if ck in ("fl", "fr", "br", "bl"):
                        corner_fillets[ck] = r_val
                actions.append(f"已对指定棱角倒圆角 R{r_val:g}")
            else:
                edge_fillet = r_val
                corner_fillets = {}
                actions.append(f"已设置零件四角外倒圆 R{r_val:g}")

        elif op_name == "set_chamfer":
            c_val = max(0.0, min(3.5, float(raw_op.get("chamfer", 1.0))))
            edges = raw_op.get("edges")
            if isinstance(edges, list) and edges:
                for ek in edges:
                    if ek in ("top_front", "top_back", "top_left", "top_right"):
                        edge_chamfers[ek] = c_val
            else:
                edge_chamfer = c_val
                edge_chamfers = {}
            if c_val >= 0.2:
                idx_ch = next((i for i, f in enumerate(next_ft) if f.type == "chamfer_edge"), -1)
                ch_f = FeatureItem(
                    id=next_ft[idx_ch].id if idx_ch >= 0 else "f_chamfer_outer",
                    name=f"顶面外边倒斜角 C{c_val:g}",
                    type="chamfer_edge",
                    x=round(lx / 2.0, 2),
                    y=round(ly / 2.0, 2),
                    length=lx,
                    width=ly,
                    depth=c_val,
                    chamfer=c_val,
                )
                if idx_ch >= 0:
                    next_ft[idx_ch] = ch_f
                else:
                    next_ft.append(ch_f)
            actions.append(f"已设置倒斜角 C{c_val:g}（自动联动 T08 90° 倒角刀）")

        elif op_name == "delete":
            targets = resolve_source_entities(raw_op.get("source_ids"))
            if targets:
                del_sk_ids = {t.id for t in targets}
                del_ft_ids = {t.linked_feature_id for t in targets if t.linked_feature_id}
                next_sk = [e for e in next_sk if e.id not in del_sk_ids]
                if del_ft_ids:
                    next_ft = [f for f in next_ft if f.id not in del_ft_ids]
                actions.append(f"已删除 {len(del_sk_ids)} 个草图图元")

    # 补全顶面飞面（若刚生成实体）
    if has_body and not any(f.type == "top_face" for f in next_ft):
        top_al = part.stock_top_allowance if part.stock_top_allowance > 0 else 1.0
        next_ft.insert(
            0,
            FeatureItem(id="f_top", name="顶面飞面找平", type="top_face", x=round(lx / 2.0, 2), y=round(ly / 2.0, 2), length=lx, width=ly, depth=top_al),
        )

    updated = part.model_copy(
        update={
            "has_body": has_body,
            "has_stock": has_stock,
            "length_x": lx,
            "width_y": ly,
            "thickness_z": lz,
            "stock_x": max(part.stock_x, lx + (4.0 if has_stock else 0.0)),
            "stock_y": max(part.stock_y, ly + (4.0 if has_stock else 0.0)),
            "stock_z": max(part.stock_z, lz + (part.stock_top_allowance if has_stock else 0.0)),
            "edge_fillet": edge_fillet,
            "edge_chamfer": edge_chamfer,
            "corner_fillets": corner_fillets,
            "edge_chamfers": edge_chamfers,
            "sketch_entities": next_sk,
            "features": next_ft,
        }
    )
    if body_update:
        updated = updated.model_copy(update=body_update)
    return updated, actions, did_extrude


async def assist_sketch_with_ai(
    part: PartModel,
    prompt: str,
    selected_sketch_ids: list[str],
    ai_config: Optional[AIProviderConfig],
    chat_history: Optional[list[AIChatTurn]] = None,
    recent_actions: Optional[list[str]] = None,
) -> AISketchAssistResponse:
    """
    全能 AI 草图与 CAD 工具调度引擎：
    AI 可自主调用中心线、直线、矩形、圆、槽、正多边形、镜像、矩形阵列、圆形/法兰阵列、等距偏移、移动旋转、
    批量拉伸切除/凸台、外倒圆 R 与外倒斜角 C 等全部工具，并由 Python 确定性几何核精准执行。
    """
    provider, base_url, api_key, model, _ = _resolve_effective_config(ai_config)
    lx, ly, lz = part.length_x, part.width_y, part.thickness_z

    if api_key or provider == "ollama":
        system_prompt = (
            "你是资深三轴 CNC CAD 草图与建模自动化专家（类 Fusion 360 / SolidWorks）。\n"
            "用户正在 2D 草图画板上画图（零件本地坐标系：左下角 (0,0)，右上角 (length_x, width_y)，零件中心为 (length_x/2, width_y/2)，单位 mm）。\n"
            "为了 100% 几何精确（杜绝心算三角函数误差），请你优先通过输出结构化 `sketch_ops` 工具调用列表来完成用户指令，后端精确 CAD 引擎会依次自动执行！\n"
            "可结合对话历史与 recent_actions 理解“刚才那个/再偏 5mm/顺便通孔拉伸”等连续指令。\n"
            "可用工具列表（每项为 JSON 对象，`op` 为工具名）：\n"
            '1. {"op":"add_centerlines","mode":"cross|vertical|horizontal"} — 添加十字/竖直/水平中心线\n'
            '2. {"op":"add_line","x1":0,"y1":40,"x2":100,"y2":40,"construction":false} — 绘制实线或构造线\n'
            '3. {"op":"add_rect","cx":50,"cy":40,"width":40,"height":24,"corner_radius":4} — 绘制矩形\n'
            '4. {"op":"add_circle","cx":25,"cy":40,"diameter":10} — 绘制圆\n'
            '5. {"op":"add_slot","cx":50,"cy":40,"width":40,"height":10} — 绘制直槽口\n'
            '6. {"op":"add_regular_polygon","cx":50,"cy":40,"sides":6,"radius":12,"rotation_deg":0} — 绘制正 N 边形（如六角沉台）\n'
            '7. {"op":"mirror","source_ids":"selected|last|all|[id]","axis":"vertical_center|horizontal_center|axis_id"} — 精确镜像对称（支持先加中心线再按中心线镜像）\n'
            '8. {"op":"rect_pattern","nx":2,"ny":2,"dx":60,"dy":44,"diameter":10,"cx":50,"cy":40} — 矩形阵列（可给定 diameter 直接居中布阵，或传入 source_ids 对已有图元按 dx/dy 阵列）\n'
            '9. {"op":"circular_pattern","count":6,"pcd":56,"diameter":8,"cx":50,"cy":40} — 圆形/法兰盘均布阵列（围绕 cx,cy 在分度圆 pcd 上均布 count 个圆，或传 source_ids）\n'
            '10. {"op":"offset","target":"outer_boundary|selected","distance":-10,"corner_radius":4} — 等距偏移（负值向内缩，正值向外扩）\n'
            '11. {"op":"move","source_ids":"selected|last","dx":10,"dy":0,"angle_deg":0,"copy":false} — 移动/旋转/复制\n'
            '12. {"op":"extrude_cut","source_ids":"last|all|selected","depth":8,"through":false,"corner_radius":4} — 批量将草图拉伸切除为 3D 孔/型腔/槽\n'
            '13. {"op":"extrude_boss","source_ids":"last|selected","height":5} — 向上拉伸凸台\n'
            '14. {"op":"extrude_body","source_ids":"last|selected","thickness":20} — 空白草图拉伸为零件 3D 本体+毛坯\n'
            '15. {"op":"set_fillet","radius":5,"corners":["fl","fr","br","bl"]} — 外倒圆 R（省略 corners 则改全部四角）\n'
            '16. {"op":"set_chamfer","chamfer":1.0,"edges":["top_front",...]} — 顶面外边倒斜角 C 并自动加 T08 倒角刀特征\n'
            '17. {"op":"delete","source_ids":"selected|last|all"} — 删除指定草图图元及关联特征\n'
            "规则：\n"
            "- 如果用户只说画/加/偏移/镜像/阵列草图而没提拉伸/掏孔/挖槽/打孔，不要自己调 extrude_*；一旦明确说「通孔/盲孔/拉伸/切除/掏/挖/凸台/生成零件」，末尾务必紧跟 extrude_cut / extrude_boss / extrude_body！\n"
            "- 如果要基于「当前选中图元」做镜像/阵列/偏移/删除，请填 source_ids='selected'（若 selected_sketch_ids 为空但刚建了新图元则填 'last'）。\n"
            "- 若用户纯粹要求撤销上一步/重做，请在顶层返回 `\"undo_steps\": 1` 或 `\"redo_steps\": 1` 且 `sketch_ops` 为 `[]`。\n"
            "- 严格返回 JSON 对象，`summary` 控制在 25 字以内：\n"
            '{"summary":"已完成 6 孔法兰阵列并拉伸通孔","undo_steps":0,"redo_steps":0,"sketch_ops":[...]}'
        )
        user_ctx = {
            "user_prompt": prompt,
            "recent_actions": (recent_actions or [])[-8:],
            "selected_sketch_ids": selected_sketch_ids,
            "has_body": part.has_body,
            "has_stock": part.has_stock,
            "part_bounds": {"length_x": lx, "width_y": ly, "thickness_z": lz},
            "edge_fillet": part.edge_fillet,
            "edge_chamfer": part.edge_chamfer,
            "sketch_entities": [e.model_dump() for e in part.sketch_entities],
            "features": [f.model_dump(exclude={"engrave_strokes"}) for f in part.features],
        }
        payload = {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                *_build_history_messages(chat_history, limit=20),
                {"role": "user", "content": json.dumps(user_ctx, ensure_ascii=False)},
            ],
            "max_tokens": 4096,
        }
        if provider == "deepseek":
            payload["reasoning_effort"] = _reasoning_effort_for(ai_config)

        try:
            resp = await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=55.0, max_retries=2)
            if resp.status_code == 200:
                data = resp.json()
                actual_model = data.get("model", model)
                parsed = _extract_json_block(data["choices"][0]["message"]["content"])
                undo_steps = max(0, min(10, int(parsed.get("undo_steps") or 0)))
                redo_steps = max(0, min(10, int(parsed.get("redo_steps") or 0)))
                if undo_steps > 0 or redo_steps > 0:
                    return AISketchAssistResponse(
                        used_live_ai=True,
                        provider_label=f"{provider.upper()} · {actual_model}",
                        summary=str(parsed.get("summary") or (f"已撤销 {undo_steps} 步" if undo_steps else f"已重做 {redo_steps} 步")),
                        actions=[],
                        auto_exit_to_3d=False,
                        part=part,
                        undo_steps=undo_steps,
                        redo_steps=redo_steps,
                    )
                raw_ops = parsed.get("sketch_ops")
                if isinstance(raw_ops, list) and len(raw_ops) > 0:
                    updated_part, exec_actions, did_extrude = _execute_sketch_ops(part, raw_ops, selected_sketch_ids)
                    return AISketchAssistResponse(
                        used_live_ai=True,
                        provider_label=f"{provider.upper()} · {actual_model}",
                        summary=str(parsed.get("summary") or "；".join(exec_actions) or "已完成 AI 草图操作。"),
                        actions=exec_actions[:8],
                        auto_exit_to_3d=did_extrude,
                        part=updated_part,
                        undo_steps=0,
                        redo_steps=0,
                    )
        except Exception:
            pass

    # 离线全能规则兜底（直接构造精确 sketch_ops 交给同一套 CAD 工具引擎执行）
    if any(k in prompt for k in ("撤销", "撤回", "回到上一步")) and not any(k in prompt for k in ("删掉", "删除")):
        return AISketchAssistResponse(
            used_live_ai=False,
            provider_label="本地草图几何助手",
            summary="已撤销上一步操作",
            actions=[],
            auto_exit_to_3d=False,
            part=part,
            undo_steps=1,
            redo_steps=0,
        )
    if any(k in prompt for k in ("重做", "恢复撤销")) or prompt.strip().lower() == "redo":
        return AISketchAssistResponse(
            used_live_ai=False,
            provider_label="本地草图几何助手",
            summary="已重做上一步操作",
            actions=[],
            auto_exit_to_3d=False,
            part=part,
            undo_steps=0,
            redo_steps=1,
        )

    ops: list[dict] = []
    if any(k in prompt for k in ("删除", "删掉", "移除", "去掉")):
        ops.append({"op": "delete", "source_ids": "selected" if selected_sketch_ids else "last"})
    if "中心线" in prompt or "十字" in prompt:
        ops.append({"op": "add_centerlines", "mode": "cross"})

    # 圆形/法兰阵列识别
    cpat_m = re.search(r"(\d+)\s*个.*?(?:[Øø]?\s*(\d+(?:\.\d+)?))?.*?(?:圆阵|圆形阵列|均布|法兰)", prompt)
    pcd_m = re.search(r"(?:分度圆|直径|PCD|pcd|圆周)\s*[RØø]?\s*(\d+(?:\.\d+)?)", prompt)
    if "圆阵" in prompt or "圆形阵列" in prompt or "均布" in prompt or "法兰" in prompt:
        cnt = int(cpat_m.group(1)) if cpat_m else 6
        d_m = re.search(r"[Øø]\s*(\d+(?:\.\d+)?)", prompt)
        hole_d = float(d_m.group(1)) if d_m else 8.0
        pcd_val = float(pcd_m.group(1)) if pcd_m else round(min(lx, ly) * 0.65, 1)
        if pcd_val == hole_d:
            pcd_val = round(min(lx, ly) * 0.65, 1)
        ops.append({"op": "circular_pattern", "count": cnt, "pcd": pcd_val, "diameter": hole_d, "cx": lx / 2.0, "cy": ly / 2.0})

    # 矩形阵列识别 (如 2×2 或 3x2)
    rpat_m = re.search(r"(\d+)\s*[×xX*]\s*(\d+).*?阵列", prompt)
    if rpat_m:
        nx, ny = int(rpat_m.group(1)), int(rpat_m.group(2))
        d_m = re.search(r"[Øø]\s*(\d+(?:\.\d+)?)", prompt)
        sp_m = re.search(r"间距\s*(\d+(?:\.\d+)?)\s*[×xX*,]\s*(\d+(?:\.\d+)?)", prompt)
        ops.append({
            "op": "rect_pattern",
            "nx": nx,
            "ny": ny,
            "dx": float(sp_m.group(1)) if sp_m else round(lx * 0.55, 1),
            "dy": float(sp_m.group(2)) if sp_m else round(ly * 0.55, 1),
            "diameter": float(d_m.group(1)) if d_m else 10.0,
        })

    # 等距偏移识别
    off_m = re.search(r"偏移\s*([-+]?\d+(?:\.\d+)?)", prompt)
    if off_m:
        dist = float(off_m.group(1))
        if ("内" in prompt or "缩" in prompt) and dist > 0:
            dist = -dist
        ops.append({"op": "offset", "target": "outer_boundary", "distance": dist, "corner_radius": 4.0})

    # 正多边形识别
    if "正六边形" in prompt or "六边形" in prompt:
        r_hex = re.search(r"[Rr半径]\s*(\d+(?:\.\d+)?)", prompt)
        ops.append({"op": "add_regular_polygon", "sides": 6, "radius": float(r_hex.group(1)) if r_hex else 14.0, "cx": lx / 2.0, "cy": ly / 2.0})

    # 镜像识别
    if "镜像" in prompt or "对称" in prompt:
        axis_mode = "horizontal_center" if ("水平" in prompt or "上下" in prompt) else "vertical_center"
        ops.append({"op": "mirror", "source_ids": "selected" if selected_sketch_ids else "last", "axis": axis_mode})

    # 倒角 / 倒圆角
    c_m = re.search(r"[Cc]\s*(\d+(?:\.\d+)?)", prompt)
    if c_m or "倒斜角" in prompt or "去毛刺" in prompt:
        ops.append({"op": "set_chamfer", "chamfer": float(c_m.group(1)) if c_m else 1.0})
    r_m = re.search(r"[Rr]\s*(\d+(?:\.\d+)?)", prompt)
    if r_m and ("外" in prompt or "四角" in prompt or "倒圆" in prompt):
        ops.append({"op": "set_fillet", "radius": float(r_m.group(1))})

    # 拉伸切除 / 凸台
    if any(k in prompt for k in ("拉伸", "切除", "通孔", "盲孔", "掏", "挖")):
        dep_m = re.search(r"深\s*(\d+(?:\.\d+)?)", prompt)
        ops.append({
            "op": "extrude_cut",
            "source_ids": "last",
            "depth": float(dep_m.group(1)) if dep_m else 8.0,
            "through": "通孔" in prompt or "穿透" in prompt,
        })

    if ops:
        updated, actions, did_extrude = _execute_sketch_ops(part, ops, selected_sketch_ids)
        return AISketchAssistResponse(
            used_live_ai=False,
            provider_label="本地 CAD 工具执行引擎",
            summary="；".join(actions),
            actions=actions,
            auto_exit_to_3d=did_extrude,
            part=updated,
        )

    return AISketchAssistResponse(
        used_live_ai=False,
        provider_label="本地草图几何助手",
        summary="未识别到具体几何操作，可输入例如：加十字中心线、镜像、6孔圆形阵列、向内偏移10mm、倒圆角R5 或 拉伸通孔。",
        actions=[],
        auto_exit_to_3d=False,
        part=part,
    )
