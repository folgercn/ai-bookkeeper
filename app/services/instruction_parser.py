import json
import re
from typing import Dict, Any, List, Optional
from app.services.llm_parser import LLMParser, build_reasoning_options
from app.config import settings
from app.utils.audit_logger import log_llm_conversation


class InstructionParser:
    def __init__(self, llm_parser: LLMParser):
        self.llm = llm_parser

    @staticmethod
    def _try_local_fast_parse(user_input: str, batch_context: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        """
        高频确定性指令本地毫秒级快路解析（无需调用远程大模型）：
        - "全部确认" / "确认全部" / "确认" / "ok"
        - "全部取消" / "取消全部" / "取消"
        - "确认1" / "1和2确认" / "确认 1, 2"
        - "删除1" / "删除 1, 2"
        """
        text = (user_input or "").strip()
        if not text:
            return None

        pending_ids = [i["temp_id"] for i in batch_context.get("items", []) if i.get("status") == "pending"]

        # 1. 全部确认
        if text in {"全部确认", "确认全部", "全确认", "确认", "ok", "OK", "yes", "YES"}:
            return [{"type": "confirm", "targets": pending_ids}]

        # 2. 全部取消
        if text in {"全部取消", "取消全部", "全取消", "取消", "全部删除", "删除全部"}:
            return [{"type": "cancel_all"}]

        # 3. 指定编号确认，如 "1和2确认"、"确认1"、"确认 1,2"
        m_confirm = re.match(r"^(?:确认\s*([0-9,，、和与\s]+)|([0-9,，、和与\s]+)\s*确认)$", text)
        if m_confirm:
            raw_nums = m_confirm.group(1) or m_confirm.group(2)
            tids = [int(n) for n in re.findall(r"\d+", raw_nums)]
            if tids:
                return [{"type": "confirm", "targets": tids}]

        # 4. 指定编号删除，如 "删除1"、"删除 1和2"、"1和2删除"
        m_delete = re.match(r"^(?:(?:删除|删掉|去掉)\s*([0-9,，、和与\s]+)|([0-9,，、和与\s]+)\s*(?:删除|删掉|去掉))$", text)
        if m_delete:
            raw_nums = m_delete.group(1) or m_delete.group(2)
            tids = [int(n) for n in re.findall(r"\d+", raw_nums)]
            if tids:
                return [{"type": "delete", "targets": tids}]

        return None

    async def parse_instruction(self, user_input: str, batch_context: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        优先通过本地毫秒级快路解析常见确认/删除指令；
        复杂自然语言修改指令则交由 LLM 结合紧凑分类树解析。
        """
        if self.llm.is_mock:
            if "全部确认" in user_input:
                tids = [i["temp_id"] for i in batch_context["items"] if i["status"] == "pending"]
                return [{"type": "confirm", "targets": tids}]
            if "1和2确认" in user_input:
                return [
                    {"type": "confirm", "targets": [1, 2]},
                    {"type": "modify", "targets": [3], "modifications": {"amount": 120.0, "main_category": "交通", "sub_category": "充值"}},
                ]
            return []

        # 本地毫秒级直通快路（如点击“全部确认”按钮或输入简单确认/删除指令）
        fast_actions = self._try_local_fast_parse(user_input, batch_context)
        if fast_actions is not None:
            return fast_actions

        compact_cats = LLMParser._format_compact_categories(batch_context.get("categories"))

        system_prompt = f"""你是一个记账指令解析助手。用户正在查看待确认账单批次，请将用户的自然语言修改/确认指令转换为 JSON 操作序列。

## 当前批次内容 (batch_id: {batch_context['batch_id']}):
{json.dumps(batch_context['items'], ensure_ascii=False)}

## 用户的分类体系:
{compact_cats}

## 用户的家庭成员 (消费人 consumer):
{json.dumps(batch_context.get('user_payees') or ["付骏", "付清辰", "吴贤芳", "全家"], ensure_ascii=False)}

## 用户的资产账户 (linked_asset):
{json.dumps(batch_context.get('user_assets', []), ensure_ascii=False)}

## 输出要求
必须返回一个 JSON 对象，包含 `actions` 列表（支持 type: "confirm" | "modify" | "delete" | "cancel_all"）：
{{
  "actions": [
    {{"type": "confirm", "targets": [1, 2]}},
    {{"type": "modify", "targets": [3], "modifications": {{"amount": 100.0, "main_category": "购物", "sub_category": "网购", "consumer": "吴贤芳", "remark": "新的备注"}}}},
    {{"type": "delete", "targets": [4]}},
    {{"type": "cancel_all"}}
  ]
}}
注意：若当前批次只有 1 条记录且用户未指定编号（如直接说“金额改为50”或“分类改为餐饮堂食”），默认 targets 为 `[1]`。
"""
        payload = {
            "model": settings.OPENROUTER_MODEL,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_input},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.0,
        }
        payload.update(build_reasoning_options(settings.OPENROUTER_MODEL))

        try:
            response = await self.llm.client.post("/chat/completions", json=payload)
            response.raise_for_status()
            result = response.json()
            content_str = result.get("choices", [{}])[0].get("message", {}).get("content", "{}")
            parsed = json.loads(content_str)

            await log_llm_conversation(
                type="instruction_parse",
                user_id=batch_context.get("user_id", "unknown"),
                batch_id=batch_context.get("batch_id"),
                system_prompt=system_prompt,
                user_input=user_input,
                response=parsed,
            )

            return parsed.get("actions", [])
        except Exception as e:
            print(f"指令解析失败: {e}")
            return []
