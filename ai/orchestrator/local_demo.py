"""AI 组真实文件演示：无模型、无订单、无链上交易、无模拟成果。"""
import hashlib
import html
import json
import subprocess
import sys
from pathlib import Path

from shared.config import ROOT


def execute(module, *args):
    subprocess.run([sys.executable, "-m", module, *args], cwd=ROOT, check=True)


def main():
    execute("ai.org2_agents.demo")
    records = []
    for source in ("csv", "xlsx"):
        execute("ai.org3_agents.demo", "--source", source)
        for scope in ("clean", "chart"):
            execute("ai.reviewer.demo", "--source", source, "--scope", scope)
        analysis_path = ROOT / "runtime" / "org2-demo" / source / "analysis.json"
        analysis = json.loads(analysis_path.read_text(encoding="utf8"))
        changes_path = analysis_path.with_name("changes.json")
        changes = json.loads(changes_path.read_text(encoding="utf8"))
        if analysis["valid_rows"] != 4 or analysis["total_fen"] != 45000 or changes["excluded_rows"] != 1:
            raise RuntimeError("合成销售样表结果不符合项目基准")
        artifacts = []
        for path in (analysis_path, changes_path, analysis_path.with_name("cleaned.csv"),
                     ROOT / "runtime" / "org3-demo" / source / "charts" / "charts.png",
                     ROOT / "runtime" / "org3-demo" / source / "charts" / "report.pdf"):
            content = path.read_bytes()
            artifacts.append({"path": path.relative_to(ROOT / "runtime").as_posix(),
                              "sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content)})
        records.append({"source": source, "input_rows": 5, "valid_rows": analysis["valid_rows"],
                        "excluded_rows": changes["excluded_rows"], "total_fen": analysis["total_fen"],
                        "review_scope": "clean/chart", "artifacts": artifacts})
    directory = ROOT / "runtime" / "ai-integration"
    directory.mkdir(parents=True, exist_ok=True)
    summary = {"scope": "LOCAL_FILES", "model_used": False, "blockchain_used": False, "records": records}
    (directory / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8")
    cards = []
    for row in records:
        links = "".join(f'<li><a href="../{html.escape(a["path"], quote=True)}">{html.escape(Path(a["path"]).name)}</a>'
                        f'<small>SHA-256: {a["sha256"]}</small></li>' for a in row["artifacts"])
        source = row["source"]
        cards.append(f'<section><h2>{source.upper()} 输入</h2><p>5 行输入 → 4 行有效，排除 1 行；销售额 450.00 元。</p>'
                     f'<img src="../org3-demo/{source}/charts/charts.png" alt="销售分析图表"><ul>{links}</ul></section>')
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>AI 组本地真实文件演示</title>
<style>body{font-family:system-ui,"Microsoft YaHei",sans-serif;max-width:1100px;margin:40px auto;padding:0 24px;color:#15324b;background:#f4f7fa}section{background:white;padding:24px;margin:24px 0;border-radius:12px}img{width:100%}small{display:block;font:12px monospace;overflow-wrap:anywhere;margin:6px 0 16px}a{color:#235b98}aside{background:#fff2ce;padding:18px;border-radius:8px}li{margin:12px 0}</style>
<h1>08 / 09 / 10 本地文件联调</h1><aside>真实读取合成销售表，运行清洗、统计、绘图和中文 PDF 生成；清洗与图表已独立复算通过。此页不代表 HTTP 订单、真实链上存证、分账、退款或报告文字评审通过。经营建议需要另配模型。</aside>'''
    (directory / "index.html").write_text(page + "".join(cards) + "</html>", encoding="utf8")
    print("本地真实文件演示通过。查看 runtime/ai-integration/index.html 或 summary.json。")


if __name__ == "__main__":
    main()
