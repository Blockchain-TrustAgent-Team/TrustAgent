"""单模块功能演示，仅读取仓库合成样表；不模拟订单、交易或结算。"""

from ai.org2_agents.sales import analyze, clean, cleaned_csv, json_bytes, read_table
from shared.config import ROOT


def main():
    for extension in ("csv", "xlsx"):
        source = ROOT / "datasets" / "sales" / ("sales." + extension)
        content = source.read_bytes()
        valid, changes = clean(read_table(content, source.name))
        cleaned = cleaned_csv(valid)
        analysis = analyze(read_table(cleaned, "cleaned.csv"))
        destination = ROOT / "runtime" / "org2-demo" / extension
        destination.mkdir(parents=True, exist_ok=True)
        for name, data in (("cleaned.csv", cleaned), ("changes.json", json_bytes(changes)),
                           ("analysis.json", json_bytes(analysis))):
            (destination / name).write_bytes(data)
        print(f"{source.name}: input_rows={changes['input_rows']}, valid_rows={analysis['valid_rows']}, "
              f"total_fen={analysis['total_fen']} -> {destination}")


if __name__ == "__main__":
    main()
