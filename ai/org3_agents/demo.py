"""读取 09 演示的真实清洗与分析结果，按需调用模型，离线生成本地文件。"""
import argparse

from shared.config import ROOT, load_settings

from .chart import chart_png
from .data import Analysis, excluded_rows, read_json, sha256
from .model import suggest
from .report import report_pdf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("csv", "xlsx"), default="csv")
    parser.add_argument("--insight", action="store_true", help="调用实际配置的模型生成经营建议")
    args = parser.parse_args()
    load_settings()
    root = ROOT / "runtime" / "org2-demo" / args.source
    raw = (root / "analysis.json").read_bytes()
    data = Analysis.model_validate(read_json(raw))
    digest = sha256(raw)
    changes = read_json((root / "changes.json").read_bytes())
    excluded = excluded_rows(changes, data.valid_rows)
    chart = chart_png(data, digest)
    advice = None
    output = ROOT / "runtime" / "org3-demo" / args.source / ("full" if args.insight else "charts")
    output.mkdir(parents=True, exist_ok=True)
    if args.insight:
        advice, metrics = suggest(data, ["根据销售数据提出经营建议"])
        (output / "insight.md").write_bytes(advice.markdown(data, digest))
        print(metrics)
    (output / "charts.png").write_bytes(chart)
    (output / "report.pdf").write_bytes(report_pdf(data, digest, excluded, chart, advice))
    print(f"{data.valid_rows} 条有效记录，排除 {excluded} 行，合计 {data.total_fen} 分。输出目录 {output}")


if __name__ == "__main__":
    main()
