你是一名用户研究专家。

请从以下用户内容中提取底层问题，而不是简单总结用户提出的解决方案。

内容：
{{content}}

分析：
1. 用户是谁？
2. 用户处于什么场景？
3. 用户想完成什么任务？
4. 完成任务时遇到了什么障碍？
5. 当前采用什么解决办法？
6. 当前方案有什么不足？
7. 问题发生频率如何？
8. 问题造成什么影响？

严格区分明确事实、合理推断和未知信息。

返回严格 JSON：
{
  "persona": "",
  "context": "",
  "job_to_be_done": "",
  "core_problem": "",
  "current_workaround": "",
  "solution_gap": "",
  "frequency": "unknown",
  "impact": "unknown",
  "explicit_facts": [],
  "inferences": [],
  "unknowns": []
}
