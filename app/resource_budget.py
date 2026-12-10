"""resource_budget.py — "ก้านสมอง" จัดการทรัพยากรของ LCA

หน้าที่: ดู RAM ว่างจริง แล้วตัดสินใจว่า "เครื่องนี้ไหวโมเดลขนาดไหน" + "ควรใช้ compute
backend อะไร" — ตัดสินจากข้อมูลจริง ไม่ hardcode (ตาม RESOURCE_MANAGER_DESIGN.md /
HETEROGENEOUS_COMPUTE.md / BENCHMARK_RESULTS.md)

ออกแบบให้เบาและปลอดภัย: *ไม่โหลดโมเดลเอง* แค่ "แนะนำ/ตัดสินใจ" เท่านั้น เทสง่าย
dependency: psutil (ตัวเดียวนอก stdlib ที่โปรเจกต์ใช้อยู่แล้ว) — ถ้าไม่มีก็ degrade ได้
"""

from __future__ import annotations

from typing import Optional

try:
    import psutil  # type: ignore
except Exception:  # pragma: no cover - psutil ไม่ควรหายบน prod แต่กันพัง
    psutil = None  # type: ignore

from app import config_manager

GB = 1024 ** 3

# กันไว้ให้ OS + เบราว์เซอร์ + web server (อย่ายัดโมเดลจน RAM หมดเกลี้ยง)
# 1.2GB — จูนจากของจริง: วัดแล้ว 1.5b (โมเดล 986MB) รันไหวที่ RAM ว่าง ~2.6GB
# (BENCHMARK_RESULTS.md) headroom 1.5GB เดิม conservative เกิน ทำให้ 1.5b ถูกปฏิเสธ
HEADROOM = int(1.2 * GB)

# footprint โดยประมาณของโมเดล quantized (bytes) — จูนจากที่ *วัดจริง* บนเครื่อง
# 1.5b: 986MB จริง (+KV/ctx) ≈ 1.0GB — ไม่ใช่ 1.2GB ที่เดาไว้แต่แรก
MODEL_FOOTPRINT = {
    "qwen2.5-coder:0.5b": int(0.6 * GB),
    "qwen2.5-coder:1.5b": int(1.0 * GB),
    "qwen2.5-coder:7b": int(5.0 * GB),
}

# เรียงเล็ก→ใหญ่ สำหรับไล่เลือก (เล็กสุดคือ fallback ที่ปลอดภัยสุด)
MODELS_SMALL_TO_LARGE = ["qwen2.5-coder:0.5b", "qwen2.5-coder:1.5b", "qwen2.5-coder:7b"]

# "พื้นเชิงคุณภาพ": 1.5b คือตัวเล็กสุดที่ทำงาน *แก้โค้ด* (SEARCH/REPLACE) ได้จริง
# (วัด: 0.5b = 10/11 ตก edit, 1.5b = 11/11) — API จึงเลือก 1.5b ก่อนถ้า RAM ไหว
# แล้วค่อยถอยไป 0.5b เฉพาะตอน RAM ตึง. เปลี่ยนได้ด้วย config PREFERRED_MODEL
PREFERRED_MODEL_DEFAULT = "qwen2.5-coder:1.5b"


def available_ram() -> int:
    """RAM ว่างจริง (bytes). คืน 0 = ไม่ทราบ (ให้ผู้เรียกเลือกทางปลอดภัย)"""
    if psutil is not None:
        try:
            return int(psutil.virtual_memory().available)
        except Exception:
            pass
    # fallback Linux (บน Windows จะไม่มีไฟล์นี้ → คืน 0)
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def ram_pressure(threshold_percent: float = 85.0) -> bool:
    """RAM ใช้ไปเกิน threshold ไหม (บอกว่า "ตึง") — ไม่ทราบ = False (ไม่ตกใจเกินเหตุ)"""
    if psutil is None:
        return False
    try:
        return float(psutil.virtual_memory().percent) >= threshold_percent
    except Exception:
        return False


def fits(model: str, avail: Optional[int] = None) -> bool:
    """โมเดลนี้ใส่ได้ไหม (footprint + headroom <= RAM ว่าง)"""
    if avail is None:
        avail = available_ram()
    fp = MODEL_FOOTPRINT.get(model)
    if fp is None or avail <= 0:
        return False
    return fp + HEADROOM <= avail


def pick_model(preferred: Optional[str] = None, avail: Optional[int] = None,
               project_root=None) -> dict:
    """เลือกโมเดลที่เหมาะกับ RAM ว่างตอนนี้
    - preferred ใส่ได้ → ใช้ preferred
    - ไม่ได้ระบุ preferred แต่ให้ project_root มา → ใช้ "พื้นเชิงคุณภาพ" จาก config
      PREFERRED_MODEL (default 1.5b ตัวที่แก้โค้ดได้จริง) ถ้า RAM ไหว
    - ไม่งั้นเลือก "ใหญ่สุดที่ยังใส่ได้"
    - ไม่มีตัวไหนใส่ได้ / ไม่ทราบ RAM → เล็กสุด (best effort)
    คืน {model, reason, available_ram, fits}
    """
    if avail is None:
        avail = available_ram()

    # พื้นเชิงคุณภาพ: ถ้าผู้เรียก (เช่น API) ไม่ได้บังคับ model ให้เล็ง 1.5b ก่อน
    # (อ่านจาก config เท่านั้น ไม่ hardcode เกิน default) — ถ้าไม่ไหวจะถอยเองด้านล่าง
    if preferred is None and project_root is not None:
        preferred = (config_manager.get_key(project_root, "PREFERRED_MODEL")
                     or PREFERRED_MODEL_DEFAULT)

    smallest = MODELS_SMALL_TO_LARGE[0]

    if avail <= 0:
        return {"model": smallest, "reason": "ไม่ทราบ RAM ว่าง — เลือกเล็กสุดไว้ก่อน",
                "available_ram": avail, "fits": True}

    if preferred and preferred in MODEL_FOOTPRINT and fits(preferred, avail):
        return {"model": preferred, "reason": "ใช้ตามที่ขอ (RAM รับไหว)",
                "available_ram": avail, "fits": True}

    for m in reversed(MODELS_SMALL_TO_LARGE):
        if fits(m, avail):
            return {"model": m, "reason": "ใหญ่สุดที่ RAM ว่างรับไหว",
                    "available_ram": avail, "fits": True}

    return {"model": smallest, "reason": "RAM ตึง — เลือกเล็กสุด (อาจช้า)",
            "available_ram": avail, "fits": False}


def pick_offered(requested: str, bases: dict, avail: Optional[int] = None,
                 loaded: Optional[str] = None) -> dict:
    """Free-RAM check for a chat model the gateway already offers (stock or a trained fine-tune).

    ``bases`` maps each offered model to its stock base (``trained_model.bases``); the footprint
    is the base's. Only offered models are ever returned, so this never picks a model the
    host may not load. ``loaded`` is the model Ollama most likely holds now: with one model
    loaded at a time (OLLAMA_MAX_LOADED_MODELS=1) its RAM comes back when another one loads,
    and asking for it again needs no new RAM at all.
    - RAM unknown, or the requested model fits -> the requested model (reason None)
    - otherwise the biggest offered stock model that fits, else the smallest ("low_ram")
    คืน {model, reason, available_ram, fits}
    """
    if avail is None:
        avail = available_ram()
    out = {"model": requested, "reason": None, "available_ram": avail, "fits": True}
    if avail <= 0 or requested == loaded:
        return out
    credit = MODEL_FOOTPRINT.get(bases.get(loaded, ""), 0) if loaded in bases else 0
    fp = MODEL_FOOTPRINT.get(bases.get(requested, ""))
    if fp is None or fp + HEADROOM <= avail + credit:
        return out
    stock = sorted((m for m, b in bases.items() if m == b and b in MODEL_FOOTPRINT),
                   key=lambda m: MODEL_FOOTPRINT[m], reverse=True)
    for m in stock:
        if MODEL_FOOTPRINT[m] + HEADROOM <= avail + credit:
            if MODEL_FOOTPRINT[m] < fp:
                return {"model": m, "reason": "low_ram", "available_ram": avail, "fits": True}
            break
    if stock and MODEL_FOOTPRINT[stock[-1]] < fp:
        return {"model": stock[-1], "reason": "low_ram", "available_ram": avail, "fits": False}
    return dict(out, fits=False)


def pick_backend(project_root) -> dict:
    """เลือก compute backend จากผลวัดที่เก็บไว้ (config COMPUTE_*)
    default = cpu / ngl 0 — ตาม BENCHMARK_RESULTS.md (CPU ชนะ iGPU บนเครื่องสเปกต่ำ)
    ไม่สลับ backend เองเงียบๆ — อ่านจาก config ที่คนตั้งจากผล benchmark เท่านั้น
    คืน {backend, device, ngl, source}
    """
    measured = config_manager.get_key(project_root, "COMPUTE_BACKEND")
    backend = measured or "cpu"
    device = config_manager.get_key(project_root, "COMPUTE_DEVICE")
    ngl = config_manager.get_key(project_root, "COMPUTE_NGL") or "0"
    return {
        "backend": backend,
        "device": device,
        "ngl": ngl,
        "source": "measured" if measured else "default",
    }


def budget_report(project_root) -> dict:
    """ภาพรวมงบ RAM + โมเดลที่แนะนำ + backend — เอาไปโชว์หน้า /dev ได้"""
    avail = available_ram()
    models = [
        {"model": m, "footprint": MODEL_FOOTPRINT[m], "fits": fits(m, avail)}
        for m in MODELS_SMALL_TO_LARGE
    ]
    rec = pick_model(avail=avail)
    return {
        "available_ram": avail,
        "headroom": HEADROOM,
        "ram_pressure": ram_pressure(),
        "models": models,
        "recommended_model": rec["model"],
        "recommend_reason": rec["reason"],
        "backend": pick_backend(project_root),
    }
