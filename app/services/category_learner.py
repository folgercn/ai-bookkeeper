import re
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional

from app.models.tables import Category

# 无需重复写入 keywords 的泛化高频词（分类名或基础词表中已涵盖）
GENERIC_STOPWORDS = {
    "早餐", "早饭", "午餐", "午饭", "晚餐", "晚饭", "正餐", "吃饭", "吃午饭", "吃晚饭",
    "住宿", "酒店", "机票", "高铁", "火车", "火车票", "高铁票", "水费", "电费", "燃气费",
    "学费", "饭卡", "饭卡充值", "零花钱", "每月零用钱", "淘宝购物", "淘宝消费", "买菜"
}


def extract_clean_keyword(text: Optional[str]) -> Optional[str]:
    """
    从商户名或备注中提纯具有复用价值的分类触发词：
    1. 剥离日期/月份/天数/人数等一次性流水修饰（如 '8月4日至9日'、'24日晚'、'2晚'、'4人餐'）；
    2. 过滤过长句子（>10字）或纯数字/泛化停用词。
    """
    if not text:
        return None
    s = text.strip()
    # 去除括号内备注说明
    s = re.sub(r"[\(（].*?[\)）]", "", s)
    # 去除日期时间前缀，如 8月4日至9日、9月22日、24日晚、7月、2026年
    s = re.sub(r"^(\d{1,4}[年/-])?\d{1,2}月(\d{1,2}[日号]?([至到-]\d{1,2}[日号]?)?)?", "", s)
    s = re.sub(r"^\d{1,2}[日号]?[早中晚]?上?晚?", "", s)
    # 去除尾部天数/晚数/人数/枚数，如 2晚、2天、6天、4人餐、30枚
    s = re.sub(r"\s*\d+\s*(晚|天|日|人餐|人|个|枚|盒|瓶|袋|次)$", "", s)
    s = s.strip(" -—_，,。.、/\\")

    if not s or len(s) < 2 or len(s) > 10:
        return None
    if re.match(r"^[\d\s\.\+\-\*/]+$", s):
        return None
    if s in GENERIC_STOPWORDS:
        return None
    return s


class CategoryLearner:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def learn_from_correction(
        self,
        user_id: str,
        remark: Optional[str],
        main_name: Optional[str],
        sub_name: Optional[str],
        payee: Optional[str] = None,
    ):
        """
        当用户确认或修正分类时，提纯商户名与核心备注作为触发词学习，并控制单分类关键词上限（<=20）防止无限膨胀。
        """
        if not main_name or not sub_name:
            return

        candidates = []
        for raw in (payee, remark):
            kw = extract_clean_keyword(raw)
            if kw and kw != sub_name and kw != main_name and kw not in candidates:
                candidates.append(kw)

        if not candidates:
            return

        result = await self.db.execute(
            select(Category).where(
                Category.user_id == user_id,
                Category.main_name == main_name,
                Category.sub_name == sub_name,
            )
        )
        category = result.scalar_one_or_none()

        if category:
            existing = [
                k.strip()
                for k in re.split(r"[,，]", category.keywords or "")
                if k.strip()
            ]
            changed = False
            for kw in candidates:
                if kw not in existing:
                    existing.append(kw)
                    changed = True
            if changed:
                # 保留前 8 个基础种子词 + 最近学习的 12 个个性化词（上限 20 个）
                if len(existing) > 20:
                    existing = existing[:8] + existing[-12:]
                category.keywords = ",".join(existing)
