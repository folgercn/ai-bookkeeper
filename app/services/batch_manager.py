import json
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete
from typing import List, Dict, Any

from app.models.tables import StagingArea, Expense, Category
from app.utils.hash import generate_hash_id


class BatchManager:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_batch_context(self, user_id: str, batch_id: str) -> Dict[str, Any]:
        """获取批次的所有待处理条目和用户的分类体系"""
        result = await self.db.execute(
            select(StagingArea).where(
                StagingArea.user_id == user_id,
                StagingArea.batch_id == batch_id,
            ).order_by(StagingArea.temp_id)
        )
        entries = result.scalars().all()

        cat_result = await self.db.execute(
            select(Category).where(Category.user_id == user_id)
        )
        categories = [{"main": c.main_name, "sub": c.sub_name, "keywords": c.keywords} for c in cat_result.scalars().all()]

        return {
            "batch_id": batch_id,
            "items": [
                {
                    "temp_id": e.temp_id,
                    "status": e.status,
                    "data": json.loads(e.parsed_json),
                }
                for e in entries
            ],
            "categories": categories,
        }

    async def apply_actions(self, user_id: str, batch_id: str, actions: List[Dict[str, Any]]):
        """执行解析后的操作序列"""
        for action in actions:
            action_type = action.get("type")
            targets = action.get("targets", [])

            if action_type == "confirm":
                await self._confirm_items(user_id, batch_id, targets)
            elif action_type == "modify":
                await self._modify_items(user_id, batch_id, targets, action.get("modifications", {}))
            elif action_type == "delete":
                await self._delete_items(user_id, batch_id, targets)
            elif action_type == "cancel_all":
                await self._cancel_batch(user_id, batch_id)

        await self.db.commit()

    async def _confirm_items(self, user_id: str, batch_id: str, temp_ids: List[int]):
        from app.services.category_learner import CategoryLearner
        learner = CategoryLearner(self.db)

        for tid in temp_ids:
            res = await self.db.execute(
                select(StagingArea).where(
                    StagingArea.user_id == user_id,
                    StagingArea.batch_id == batch_id,
                    StagingArea.temp_id == tid,
                    StagingArea.status == "pending",
                )
            )
            entry = res.scalar_one_or_none()
            if entry:
                data = json.loads(entry.parsed_json)

                if (data.get("remark") or data.get("payee")) and data.get("main_category"):
                    await learner.learn_from_correction(
                        user_id,
                        data.get("remark"),
                        data["main_category"],
                        data.get("sub_category"),
                        payee=data.get("payee"),
                    )

                expense = Expense(
                    user_id=user_id,
                    date=data.get("date"),
                    amount=data.get("amount"),
                    main_category=data.get("main_category"),
                    sub_category=data.get("sub_category"),
                    payee=data.get("payee"),
                    remark=data.get("remark"),
                    consumer=data.get("consumer"),
                    is_essential=data.get("is_essential", 0),
                    linked_asset=data.get("linked_asset"),
                    hash_id=data.get("hash_id") or generate_hash_id(user_id, data.get("date"), data.get("amount"), data.get("remark"), data.get("payee")),
                    source_channel="interact",
                )
                self.db.add(expense)
                entry.status = "confirmed"

    async def _modify_items(self, user_id: str, batch_id: str, temp_ids: List[int], mods: Dict[str, Any]):
        from app.services.category_learner import CategoryLearner
        learner = CategoryLearner(self.db)

        for tid in temp_ids:
            res = await self.db.execute(
                select(StagingArea).where(
                    StagingArea.user_id == user_id,
                    StagingArea.batch_id == batch_id,
                    StagingArea.temp_id == tid,
                )
            )
            entry = res.scalar_one_or_none()
            if entry:
                data = json.loads(entry.parsed_json)
                data.update(mods)
                data["hash_id"] = generate_hash_id(user_id, data.get("date"), data.get("amount"), data.get("remark"), data.get("payee"))
                entry.parsed_json = json.dumps(data, ensure_ascii=False)

                # 用户主动修改了分类时立即学习该商户/备注的归类偏好
                if ("main_category" in mods or "sub_category" in mods) and data.get("main_category"):
                    await learner.learn_from_correction(
                        user_id,
                        data.get("remark"),
                        data.get("main_category"),
                        data.get("sub_category"),
                        payee=data.get("payee"),
                    )

    async def _delete_items(self, user_id: str, batch_id: str, temp_ids: List[int]):
        await self.db.execute(
            update(StagingArea)
            .where(StagingArea.user_id == user_id, StagingArea.batch_id == batch_id, StagingArea.temp_id.in_(temp_ids))
            .values(status="rejected")
        )

    async def _cancel_batch(self, user_id: str, batch_id: str):
        await self.db.execute(
            update(StagingArea)
            .where(StagingArea.user_id == user_id, StagingArea.batch_id == batch_id)
            .values(status="rejected")
        )
