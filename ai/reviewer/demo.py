"""离线复核本机交付，输出评审依据。没有链上身份，不能提交验收票。"""
import argparse
import json

from ai.org3_agents.data import sha256
from ai.org3_agents.model import ModelUnavailable
from ai.org3_agents.transport import MAX_FILE
from shared.config import ROOT, load_settings

from .audit import Artifact, inspect


def local_review(source, scope):
    inputs = ROOT / "runtime" / "org2-demo" / source
    outputs = ROOT / "runtime" / "org3-demo" / source / ("full" if scope == "full" else "charts")
    paths = {"cleaned_table": inputs / "cleaned.csv", "change_log": inputs / "changes.json"}
    caps = ["data_cleaning"]
    if scope != "clean":
        paths.update(analysis=inputs / "analysis.json", chart=outputs / "charts.png")
        caps.extend(["data_analysis", "visualization"])
    if scope in ("report", "full"):
        paths["report"] = outputs / "report.pdf"
        caps.append("report")
    if scope == "full":
        paths["insight"] = outputs / "insight.md"
        caps.append("insight")
    artifacts = []
    for kind, path in paths.items():
        if path.is_symlink() or path.stat().st_size > MAX_FILE:
            raise ValueError("本机文件超出允许范围")
        raw = path.read_bytes()
        # 本地只有文件名和当前摘要，不能声称已核验存证。
        artifacts.append(Artifact(path.name, kind, 1, path.name, sha256(raw), raw))
    original = ROOT / "datasets" / "sales" / f"sales.{source}"
    return inspect(original.read_bytes(), original.name, caps, artifacts,
                   {"description": "核验本机销售分析交付", "requirements": list(paths)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("csv", "xlsx"), default="csv")
    parser.add_argument("--scope", choices=("clean", "chart", "report", "full"), default="chart",
                        help="报告和完整方案需调用文字评审模型")
    args = parser.parse_args()
    load_settings()
    try:
        result = local_review(args.source, args.scope)
    except (OSError, ValueError, ModelUnavailable) as exc:
        print(json.dumps({"status": "PENDING", "reason": "检查本地文件、字体或模型配置",
                          "error": type(exc).__name__}, ensure_ascii=False))
        return 2
    print(json.dumps({"scope": "LOCAL", "ai_report": result}, ensure_ascii=False, indent=2))
    return 0 if result["decision"] == "APPROVE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
