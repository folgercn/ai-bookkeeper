import httpx
import json
import logging
import os
import re
from datetime import datetime
from typing import List, Optional, Dict, Any
from app.config import settings
from app.utils.audit_logger import log_llm_conversation

logger = logging.getLogger(__name__)

VALID_MAIN_CATEGORIES = {
    "餐饮", "交通", "购物", "居家", "教育", "医疗", "人情",
    "旅游", "休闲娱乐", "个人护理", "通讯", "运动", "其他"
}

ORDERED_MAIN_CATEGORIES = [
    "餐饮", "交通", "购物", "居家", "教育", "医疗", "人情",
    "旅游", "休闲娱乐", "个人护理", "通讯", "运动", "其他"
]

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
                            "date": {"type": "string"},
                            "amount": {"type": "number", "minimum": 0},
                            "main_category": {"type": "string"},
                            "sub_category": {"type": ["string", "null"]},
                            "payee": {"type": ["string", "null"]},
                            "remark": {"type": ["string", "null"]},
                            "consumer": {"type": ["string", "null"]},
                            "is_essential": {"type": "integer"},
                            "linked_asset": {"type": ["string", "null"]},
                            "confidence": {"type": "number", "minimum": 0, "maximum": 1}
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

# 全局复用的长连接客户端与模板缓存（避免每次请求重新进行 DNS + TCP + TLS 握手）
_SHARED_HTTP_CLIENT: Optional[httpx.AsyncClient] = None
_PROMPT_CACHE: Dict[str, Any] = {"mtime": 0.0, "content": ""}


def get_shared_http_client() -> httpx.AsyncClient:
    global _SHARED_HTTP_CLIENT
    if _SHARED_HTTP_CLIENT is None or _SHARED_HTTP_CLIENT.is_closed:
        _SHARED_HTTP_CLIENT = httpx.AsyncClient(
            base_url=settings.OPENROUTER_BASE_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
                "HTTP-Referer": "https://aibook.sunnywifi.cn",
                "X-Title": settings.APP_NAME,
            },
            timeout=httpx.Timeout(45.0, connect=8.0),
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20, keepalive_expiry=120.0),
        )
    return _SHARED_HTTP_CLIENT


def build_reasoning_options(model_name: Optional[str]) -> Dict[str, Any]:
    """
    针对带推理能力的 Gemini 系列模型显式配置合适的 reasoning 档位，
    兼顾复杂口语/多笔混合记账的分类准确度与可控延迟/Token 消耗。
    - Gemini 4 系列支持 low / medium / high / xhigh，配置为 medium 兼顾智能与响应速度
    - Gemini 3 系列支持 minimal
    - Gemini 2.5 Flash 支持 max_tokens=0 关闭思考
    """
    m = (model_name or "").lower()
    if "gemini-4" in m or any(alias in m for alias in ("gemini-hydrogen", "gemini-carbon", "gemini-neon", "gemini-argon")):
        return {"reasoning": {"effort": "medium"}}
    if "gemini-3" in m:
        return {"reasoning": {"effort": "minimal"}}
    if "gemini-2.5-flash" in m:
        return {"reasoning": {"max_tokens": 0}}
    return {}


class LLMParser:
    def __init__(self):
        self.client = get_shared_http_client()
        self._prompt_template = self._load_prompt_template()
        self.is_mock = "xxxxx" in settings.OPENROUTER_API_KEY or not settings.OPENROUTER_API_KEY

    def _load_prompt_template(self) -> str:
        prompt_path = "prompts/system_prompt.md"
        try:
            mtime = os.path.getmtime(prompt_path)
            if _PROMPT_CACHE["content"] and _PROMPT_CACHE["mtime"] == mtime:
                return _PROMPT_CACHE["content"]
            with open(prompt_path, "r", encoding="utf-8") as f:
                content = f.read()
            _PROMPT_CACHE["mtime"] = mtime
            _PROMPT_CACHE["content"] = content
            return content
        except FileNotFoundError:
            return "你是一个记账助手，请将用户输入解析为 JSON 格式的 items 列表。"

    @staticmethod
    def _format_compact_categories(user_categories: Optional[List[Dict]]) -> str:
        """
        将用户的二级分类与个性化触发词聚合为高信息密度、零冗余的树状列表，
        既完整保留全部个性化分类词典，又将 Prompt 体积大幅缩减。
        """
        if not user_categories:
            return "- 餐饮 / 交通 / 购物 / 居家 / 教育 / 医疗 / 人情 / 旅游 / 休闲娱乐 / 个人护理 / 通讯 / 运动 / 其他"

        grouped: Dict[str, List[str]] = {m: [] for m in ORDERED_MAIN_CATEGORIES}
        for c in user_categories:
            main_name = (c.get("main") or "").strip()
            sub_name = (c.get("sub") or "").strip()
            raw_kw = (c.get("keywords") or "").strip()
            if not main_name or not sub_name:
                continue
            if main_name not in grouped:
                grouped[main_name] = []

            if raw_kw:
                kws = []
                for k in re.split(r"[,，]", raw_kw):
                    k_clean = k.strip()
                    if k_clean and k_clean != sub_name and k_clean not in kws and len(k_clean) <= 12:
                        kws.append(k_clean)
                kw_str = "/".join(kws[:12])
                grouped[main_name].append(f"{sub_name}({kw_str})" if kw_str else sub_name)
            else:
                grouped[main_name].append(sub_name)

        lines = []
        for main_name in ORDERED_MAIN_CATEGORIES:
            subs = grouped.get(main_name, [])
            if subs:
                lines.append(f"- **{main_name}**: {' | '.join(subs)}")
        return "\n".join(lines)

    @staticmethod
    def _format_historical_examples(content: str, recent_expenses: Optional[List[Dict]]) -> str:
        """
        从用户近期真实确认的账单中，按输入词汇精准召回最相似的样本作为 Few-Shot 记忆。
        仅在命中相似历史样本时注入，避免无关样本干扰和膨胀。
        """
        if not recent_expenses:
            return "- （无特定历史同款记录，按分类体系与规则判定）"

        tokens = set()
        for word in re.findall(r"[\u4e00-\u9fa5]{2,8}|[a-zA-Z0-9]{2,15}", content or ""):
            if not word.isdigit():
                tokens.add(word.lower())
                if len(word) >= 3 and re.match(r"^[\u4e00-\u9fa5]+$", word):
                    for i in range(len(word) - 1):
                        tokens.add(word[i:i+2])

        scored = []
        seen_keys = set()
        for idx, exp in enumerate(recent_expenses):
            payee = (exp.get("payee") or "").strip()
            remark = (exp.get("remark") or "").strip()
            main_cat = (exp.get("main_category") or "").strip()
            sub_cat = (exp.get("sub_category") or "").strip()

            dedup_key = (main_cat, sub_cat, payee, remark[:8])
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            target_text = f"{payee} {remark}".lower()
            score = 0
            for t in tokens:
                if t and t in target_text:
                    score += len(t) * 2
            if score > 0:
                scored.append((score, -idx, exp))

        if not scored:
            return "- （无特定历史同款记录，按分类体系与规则判定）"

        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        matched = [item[2] for item in scored[:6]]

        lines = []
        for exp in matched:
            p_str = exp.get("payee") or "无"
            r_str = exp.get("remark") or "无"
            c_str = exp.get("consumer") or "全家"
            ess = 1 if exp.get("is_essential") == 1 else 0
            lines.append(
                f"- 商户:`{p_str}` | 备注:`{r_str}` => **{exp.get('main_category')}/{exp.get('sub_category') or '无'}** (消费人:`{c_str}`, 必需:`{ess}`)"
            )
        return "\n".join(lines)

    async def parse(self, content: str, user_categories: Optional[List[Dict]] = None, **kwargs) -> List[Dict[str, Any]]:
        """解析文字内容"""
        if self.is_mock:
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
        compact_categories = self._format_compact_categories(user_categories)
        historical_examples = self._format_historical_examples(content, kwargs.get("recent_expenses"))
        payees_json = json.dumps(kwargs.get("user_payees") or ["付骏", "付清辰", "吴贤芳", "全家"], ensure_ascii=False)
        assets_json = json.dumps(kwargs.get("user_assets", []), ensure_ascii=False)

        system_prompt = self._prompt_template.format(
            current_date=current_date,
            user_categories_compact=compact_categories,
            user_categories_json=compact_categories,
            historical_examples=historical_examples,
            user_payees_json=payees_json,
            user_assets_json=assets_json,
        )

        payload = {
            "model": settings.OPENROUTER_MODEL,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
            "response_format": EXPENSE_RESPONSE_FORMAT,
            "temperature": 0.1,
        }
        payload.update(build_reasoning_options(settings.OPENROUTER_MODEL))

        try:
            response = await self.client.post("/chat/completions", json=payload)
            response.raise_for_status()
            result = response.json()

            content_str = result.get("choices", [{}])[0].get("message", {}).get("content", "{}")
            parsed_data = json.loads(content_str)

            await log_llm_conversation(
                type="text_parse",
                user_id=kwargs.get("user_id", "unknown"),
                system_prompt=system_prompt,
                user_input=content,
                response=parsed_data,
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
            "confidence": 0.0,
        }]
