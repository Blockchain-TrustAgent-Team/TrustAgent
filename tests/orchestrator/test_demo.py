"""pytest -s 显示自测过程。外部服务为测试替身，无真实销售成果或链上交易。"""
from ai.orchestrator.engine import Engine
from ai.orchestrator.planner import Planner
from tests.orchestrator.test_orchestrator import FakeServices, plan_request, run


def test_walkthrough(tmp_path):
    from ai.orchestrator.store import Store
    store = Store(tmp_path / "demo.sqlite3")
    services = FakeServices()
    print("\n[自测演示] 规则规划；组织服务、文件引用和链上查询均为测试替身。")
    for title, text in [("仅清洗", "只去重，保留变更记录"), ("统计绘图", "已去重的表，统计并绘图"),
                        ("完整需求", "原表去重、统计、绘图、经营建议和中文 PDF 报告")]:
        plan = run(Planner(services).generate(plan_request(text)))
        print(f"{title}: " + " → ".join(p["name"] for p in plan["subtasks"]) + f"；报价 {plan['total_amount']} 积分")
    body = services.bind(plan)
    engine = Engine(store, services)
    engine.create(body, "demo")
    result = run(engine.run(body.execution_id))
    assert result["status"] == "COMPLETED"
    print(f"完整调度: {result['status']}；{len(result['children'])} 个子执行，{len(result['outputs'])} 个成果引用")
    print(f"图表与洞察最大并行数: {services.max_active}；报告在两者完成后启动。")
    print("未生成真实 PDF，未调用模型，未完成真实链上托管、验收或分账。")
    store.close()
