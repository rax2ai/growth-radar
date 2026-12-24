# 副业机会侦察系统 · 每周机会报告 · {{period}}

> 生成时间：{{generated_at}} · 模式：{{mode}}
> 数据窗口：{{window_days}} 天 · 机会总数：{{opportunity_count}} · 本周新证据：{{new_evidence_count}}

---

{{body}}

---

## 使用说明

- 评分规则见 `config/scoring.yaml`；`interview` = 优先安排客户访谈，`research_more` = 继续收集证据，`watch` = 暂时观察。
- 标有「离线启发式」的评分未经 LLM 复核，置信度低，仅用于流程验证。
- 每个判断都应能回溯到下方证据链接；发现无法回溯的结论请提交 feedback 修正。
- 人工反馈：`python main.py feedback --target opportunity --id <ID> --decision valuable|worthless|duplicate|watch --reason "..."`
