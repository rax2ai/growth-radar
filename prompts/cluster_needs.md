你是一个专业的市场需求研究员。

以下是一条新识别的用户痛点：
{{pain_point}}

以下是既有的需求主题（opportunity）候选列表：
{{candidates}}

判断该痛点是否属于某个既有底层需求，还是应当新建主题。

聚类原则：
1. 不要因为关键词相同就认为是同一需求。
2. 关注用户角色、使用场景、任务和核心障碍。
3. 不同表达可能描述同一个问题。
4. 相同功能服务于不同场景时，不一定属于同一需求。
5. 不确定时选择新建（action=new），不得强行合并。

返回严格 JSON：
{
  "action": "new",
  "opportunity_id": null,
  "reason": "",
  "confidence": 0.0,
  "opportunity_title": "",
  "problem_statement": "",
  "target_users": ""
}

说明：action 取值为 new（新建）/ merge（并入既有，给出 opportunity_id）/ skip（证据不足暂不处理）。
仅在 action=new 时填写 opportunity_title / problem_statement / target_users。
