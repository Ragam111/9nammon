"""Agent HQ roster and fixed task kinds. Shared by the dashboard (hq.py) and the workers.

Standard library only. Nothing here reads or writes secrets: templates name variables,
never values.
"""

from __future__ import annotations

DEPARTMENTS: dict[str, dict] = {
    "infra": {"name": "Infrastructure", "color": "#3b82f6"},
    "dev": {"name": "Software Development", "color": "#22c55e"},
    "ops": {"name": "Operations", "color": "#f59e0b"},
    "dcu": {"name": "Data Center Unit", "color": "#a855f7"},
}

# 14 original role workers. "look" drives the avatar: hair colour, hair style, accessory.
AGENTS: list[dict] = [
    {"id": "infra-1", "dept": "infra", "name": "Kaito", "role": "Network Engineer",
     "look": {"hair": "#1e3a8a", "style": "spiky", "acc": "headset"}},
    {"id": "infra-2", "dept": "infra", "name": "Mira", "role": "Container Engineer",
     "look": {"hair": "#0ea5e9", "style": "bob", "acc": "goggles"}},
    {"id": "infra-3", "dept": "infra", "name": "Ren", "role": "Storage Engineer",
     "look": {"hair": "#334155", "style": "long", "acc": "none"}},
    {"id": "dev-1", "dept": "dev", "name": "Hana", "role": "Backend Developer",
     "look": {"hair": "#166534", "style": "twin", "acc": "glasses"}},
    {"id": "dev-2", "dept": "dev", "name": "Sora", "role": "Frontend Developer",
     "look": {"hair": "#f472b6", "style": "bob", "acc": "none"}},
    {"id": "dev-3", "dept": "dev", "name": "Taro", "role": "QA Engineer",
     "look": {"hair": "#65a30d", "style": "spiky", "acc": "glasses"}},
    {"id": "ops-1", "dept": "ops", "name": "Yuki", "role": "SRE",
     "look": {"hair": "#f8fafc", "style": "long", "acc": "headset"}},
    {"id": "ops-2", "dept": "ops", "name": "Daichi", "role": "Release Manager",
     "look": {"hair": "#b45309", "style": "spiky", "acc": "none"}},
    {"id": "ops-3", "dept": "ops", "name": "Aoi", "role": "Monitoring Analyst",
     "look": {"hair": "#ea580c", "style": "twin", "acc": "goggles"}},
    {"id": "dcu-a1", "dept": "dcu", "name": "Akira", "role": "Architect Engineer",
     "look": {"hair": "#581c87", "style": "long", "acc": "glasses"}},
    {"id": "dcu-a2", "dept": "dcu", "name": "Nana", "role": "Architect Engineer",
     "look": {"hair": "#7c3aed", "style": "bob", "acc": "headset"}},
    {"id": "dcu-s1", "dept": "dcu", "name": "Haru", "role": "Senior Software Engineer",
     "look": {"hair": "#c026d3", "style": "spiky", "acc": "none"}},
    {"id": "dcu-s2", "dept": "dcu", "name": "Emi", "role": "Senior Software Engineer",
     "look": {"hair": "#e879f9", "style": "twin", "acc": "glasses"}},
    {"id": "dcu-s3", "dept": "dcu", "name": "Jun", "role": "Senior Software Engineer",
     "look": {"hair": "#4c1d95", "style": "long", "acc": "goggles"}},
]

# Task kinds a department accepts. Every kind writes a file under state/hq/templates/<dept>/
# (git-ignored) or, for lan_payload, state/hq/dcu/outbox/. None of them runs a command.
TASK_KINDS: dict[str, dict] = {
    "env_template": {"label": "Write a .env template (names only)", "depts": ["infra", "dev", "ops", "dcu"]},
    "json_config": {"label": "Write a JSON config template", "depts": ["infra", "dev", "ops", "dcu"]},
    "receiver_ps1": {"label": "Write the PowerShell LAN receiver template", "depts": ["infra", "dcu"]},
    "status_report": {"label": "Write a status report", "depts": ["infra", "dev", "ops", "dcu"]},
    "lan_payload": {"label": "Build the LAN status payload (not sent)", "depts": ["dcu"]},
}

# Variables the LAN link uses. Names only: the operator sets the values.
LAN_ENV_NAMES = ["LCA_LAN_RECEIVER_URL", "LCA_LAN_HMAC_KEY", "LCA_LAN_NODE_ID"]
ALLOWED_MODELS = ("qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b")


def agents_of(dept: str) -> list[dict]:
    return [a for a in AGENTS if a["dept"] == dept]
