"""本地初始化：只补缺失配置，不覆盖已有 .env，不打印令牌。"""
import secrets

from dotenv import dotenv_values

from shared.config import ROOT


def main():
    path = ROOT / ".env"
    existing = dotenv_values(path) if path.exists() else {}
    additions = {
        "ORCHESTRATOR_PLANNER": "rules",
        "ORCHESTRATOR_SERVICE_TOKEN": secrets.token_urlsafe(32),
        "ORCHESTRATOR_STATE_PATH": "runtime/orchestrator/state.sqlite3",
    }
    missing = {k: v for k, v in additions.items() if k not in existing}
    if missing:
        with path.open("a", encoding="utf8") as stream:
            stream.write("\n# 08 local orchestrator settings\n")
            stream.writelines(f"{k}={v}\n" for k, v in missing.items())
    print("08 本地配置已就绪；已有配置保留，凭证未输出。")
    if not existing.get("ORCHESTRATOR_SERVICE_TOKEN") and "ORCHESTRATOR_SERVICE_TOKEN" in existing:
        print("ORCHESTRATOR_SERVICE_TOKEN 已存在但为空，请在本机 .env 填写。")


if __name__ == "__main__":
    main()
