"""补齐本地服务调用凭证，不输出凭证，不覆盖已有值。"""

import secrets
from pathlib import Path

from dotenv import dotenv_values, set_key


ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
GROUPS = (
    ("ORCHESTRATOR_TOKEN", "ORCHESTRATOR_SERVICE_TOKEN"),
    ("EVENT_TOKEN", "BACKEND_SERVICE_TOKEN"),
    ("ORG2_AGENTS_TOKEN", "ORG2_CALLER_TOKEN", "ORG2_SERVICE_TOKEN"),
    ("ORG3_SERVICE_TOKEN",),
    ("ORG3_AGENTS_TOKEN",),
    ("AI_REVIEWER_TOKEN",),
    ("FILE_GRANT_SECRET",),
)


def prepare(path=ENV_PATH):
    values = dotenv_values(path, encoding="utf-8")
    updates = {}
    # 全部检查通过后再写入，避免配置冲突时只修改了一部分。
    for group in GROUPS:
        existing = {values[name] for name in group if values.get(name)}
        if len(existing) > 1:
            raise SystemExit("配置不一致，请检查这些字段：" + ", ".join(group))
        value = next(iter(existing)) if existing else secrets.token_urlsafe(32)
        for name in group:
            if not values.get(name):
                updates[name] = value

    for name, value in updates.items():
        set_key(path, name, value, quote_mode="never", encoding="utf-8")


def main():
    prepare()
    print("服务调用凭证配置完成，未输出凭证。")


if __name__ == "__main__":
    main()
