"""从既有网关身份生成各 AI 服务独立的本机凭证文件，不打印凭证。"""
import json
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "blockchain/network/scripts"))
from backend_gateway_env import AI_GATEWAY_CONFIG, validate_token


def ignored(path):
    result = subprocess.run(["git", "check-ignore", "-q", "--", str(path.relative_to(ROOT))], cwd=ROOT)
    if result.returncode != 0:
        raise SystemExit("凭证路径尚未被 Git 忽略，请检查 .gitignore。")


def main():
    source = ROOT / "runtime/gateway/config/actors.env"
    ignored(source)
    entries = dotenv_values(source, interpolate=False)
    try:
        actors = json.loads(entries.get("GATEWAY_ACTOR_TOKENS") or "{}")
        pending = []
        for service, (folder, name, actor) in AI_GATEWAY_CONFIG.items():
            token = validate_token(actors[actor])
            target = ROOT / "runtime" / folder / "config/gateway.env"
            ignored(target)
            pending.append((service, target, name + "=" + token + "\n"))
    except (KeyError, ValueError, TypeError):
        raise SystemExit("网关身份配置缺失或无效，请先运行网关配置脚本。") from None
    for service, target, content in pending:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        print("PREPARED " + service)
    print("AI_GATEWAY_CONFIGURATION_READY")


if __name__ == "__main__":
    main()
