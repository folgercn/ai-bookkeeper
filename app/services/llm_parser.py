import httpx
import json
import logging
from datetime import datetime
from typing import List, Optional, Dict, Any
from app.config import settings
from app.utils.audit_logger import log_llm_conversation

logger = logging.getLogger(__name__)

VALID_MAIN_CATEGORIES = {
    "餐饮", "交通", "购物", "居家", "教育", "医疗", "人情",
    "旅游", "休闲娱乐", "个人护理", "通讯", "运动", "其他"
}

MAIN_CATEGORY_ALIASES = {
    "交通工具": "交通",
    "交通出行": "交通",
    "居家生活": "居家",
    "生活缴费": "居家",
    "医疗健康": "医疗",
    "娱乐": "休闲娱乐",
    "通讯费": "通讯",
    "通信": "通讯",
}

EXPENSE_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "expense_parse_response",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "date": {
                                "type": "string",
                                "description": "消费日期，格式为 YYYY-MM-DD"
                            },
                            "amount": {
                                "type": "number",
                                "minimum": 0,
                                "description": "消费金额，纯数字"
                            },
                            "main_category": {
                                "type": "string",
                                "description": "一级分类，必须使用提示词列出的 13 个标准名称之一"
                            },
                            "sub_category": {
                                "type": ["string", "null"],
                                "description": "二级分类，优先使用提示词中的推荐二级分类；确有必要时可新增"
                            },
                            "payee": {
                                "type": ["string", "null"],
                                "description": "商户或交易对方"
                            },
                            "remark": {
                                "type": ["string", "null"],
                                "description": "核心备注"
                            },
                            "consumer": {
                                "type": ["string", "null"],
                                "description": "消费人，可为多个成员逗号分隔"
                            },
                            "is_essential": {
                                "type": "integer",
                                "description": "1 为生活必需，0 为非必需"
                            },
                            "linked_asset": {
                                "type": ["string", "null"],
                                "description": "关联资产账户"
                            },
                            "confidence": {
                                "type": "number",
                                "minimum": 0,
                                "maximum": 1
                            }
                        },
                        "required": [
                            "date", "amount", "main_category", "sub_category", "payee",
                            "remark", "consumer", "is_essential", "linked_asset", "confidence"
                        ]
                    }
                }
            },
            "required": ["items"]
        }
    }
}

class LLMParser:
    def __init__(self):
        self.client = httpx.AsyncClient(
            base_url=settings.OPENROUTER_BASE_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
                "HTTP-Referer": "https://family-accounting.app",
                "X-Title": settings.APP_NAME
            },
            timeout=60.0
        )
        self._prompt_template = self._load_prompt_template()
        self.is_mock = "xxxxx" in settings.OPENROUTER_API_KEY or not settings.OPENROUTER_API_KEY

    def _load_prompt_template(self) -> str:
        try:
            with open("prompts/system_prompt.md", "r", encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            # 兜底 Prompt
            return "你是一个记账助手，请将用户输入解析为 JSON 格式的 items 列表。"

    async def parse(self, content: str, user_categories: Optional[List[Dict]] = None, **kwargs) -> List[Dict[str, Any]]:
        """解析文字内容"""
        if self.is_mock:
            # 简单的模拟解析逻辑
            if "麦当劳" in content:
                return [
                    {"date": "2025-12-26", "amount": 35.0, "main_category": "餐饮", "sub_category": "外卖", "remark": "麦当劳", "confidence": 1.0},
                    {"date": "2025-12-26", "amount": 50.0, "main_category": "餐饮", "sub_category": "食材采购", "remark": "买菜", "confidence": 1.0},
                    {"date": "2025-12-26", "amount": 100.0, "main_category": "其他", "remark": "手机充值", "confidence": 1.0},
                ]
            if "买菜" in content:
                return [{"date": "2025-12-26", "amount": 50.5, "main_category": "餐饮", "sub_category": "食材采购", "remark": "买菜", "confidence": 1.0}]
            return self._create_manual_item(content)

        current_date = datetime.now().strftime("%Y-%m-%d")
        categories_json = json.dumps(user_categories, ensure_ascii=False) if user_categories else "[]"
        payees_json = json.dumps(kwargs.get("user_payees", []), ensure_ascii=False)
        assets_json = json.dumps(kwargs.get("user_assets", []), ensure_ascii=False)
        
        system_prompt = self._prompt_template.format(
            current_date=current_date,
            user_categories_json=categories_json,
            user_payees_json=payees_json,
            user_assets_json=assets_json
        )

        try:
            response = await self.client.post(
                "/chat/completions",
                json={
                    "model": settings.OPENROUTER_MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": content}
                    ],
                    "response_format": EXPENSE_RESPONSE_FORMAT,
                    "temperature": 0.1
                }
            )
            response.raise_for_status()
            result = response.json()
            
            # 兼容不同厂商返回格式
            content_str = result.get("choices", [{}])[0].get("message", {}).get("content", "{}")
            parsed_data = json.loads(content_str)
            
            # 记录审计日志
            await log_llm_conversation(
                type="text_parse",
                user_id=kwargs.get("user_id", "unknown"),
                system_prompt=system_prompt,
                user_input=content,
                response=parsed_data
            )
            
            return self._normalize_items(parsed_data.get("items", []))

        except Exception as e:
            logger.error(f"LLM 解析异常: {e}")
            return self._create_manual_item(content)

    def _normalize_items(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        normalized = []
        for item in items:
            if not isinstance(item, dict):
                continue

            main_category = item.get("main_category")
            main_category = MAIN_CATEGORY_ALIASES.get(main_category, main_category)
            if main_category not in VALID_MAIN_CATEGORIES:
                main_category = "其他"
                item["sub_category"] = item.get("sub_category") or "未分类"

            item["main_category"] = main_category
            item["is_essential"] = 1 if item.get("is_essential") == 1 else 0
            normalized.append(item)

        return normalized

    def _create_manual_item(self, content: str) -> List[Dict[str, Any]]:
        """解析失败时的兜底逻辑"""
        return [{
            "date": datetime.now().strftime("%Y-%m-%d"),
            "amount": 0.0,
            "main_category": "其他",
            "sub_category": "未分类",
            "remark": f"[解析失败] {content[:50]}",
            "confidence": 0.0
        }]
