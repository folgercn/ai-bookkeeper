from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from typing import List

from app.models.database import get_db
from app.models.tables import User, Category, Payee, Asset
from app.models.schemas import SuccessResponse, ConfigItem
from app.middleware.auth import verify_api_key

router = APIRouter(prefix="/config", tags=["config"])

DEFAULT_CATEGORIES = [
    ("餐饮", "食材采购", "买菜,菜市场,超市食材,水果,熟食,方便面,面包,牛奶"),
    ("餐饮", "外卖", "外卖,美团,饿了么"),
    ("餐饮", "堂食", "早餐,午餐,晚餐,正餐,火锅,烧烤,西餐,餐厅,饭店"),
    ("餐饮", "零食饮料", "零食,饮料,奶茶,烟酒糖茶"),
    ("餐饮", "咖啡饮品", "咖啡,咖啡豆,茶饮"),
    ("餐饮", "宴请聚餐", "聚餐,宴请,应酬"),
    ("交通", "打车公交", "打车,滴滴,公交,地铁,出租车,接送站"),
    ("交通", "私家车充电", "充电,特斯拉充电"),
    ("交通", "加油", "加油,油费"),
    ("交通", "停车过路", "停车,过路费,高速费"),
    ("交通", "维修保养", "保养,维修,洗车,汽车美容,车辆服务"),
    ("交通", "车险罚款", "车险,保险,罚款,违章"),
    ("购物", "日用品", "日用品,纸巾,超市"),
    ("购物", "服饰鞋包", "衣服,鞋子,包包"),
    ("购物", "数码电器", "手机,电脑,家电,电器,数码产品"),
    ("购物", "数码配件", "电脑配件,数码配件,配件"),
    ("购物", "网购", "淘宝,京东,拼多多,网购,双11,代购"),
    ("购物", "3D打印", "3D打印,3D耗材,打印机"),
    ("购物", "摄影器材", "摄影,相机,镜头"),
    ("居家", "水电燃气", "水费,电费,燃气,水电煤"),
    ("居家", "物业房租", "物业,房租"),
    ("居家", "家电家具", "家电,家具,家居用品"),
    ("居家", "家居维修", "维修,修理"),
    ("居家", "床品家纺", "床上用品,家纺,被子"),
    ("居家", "五金工具", "五金,工具"),
    ("居家", "生活用品", "生活用品,保暖用品,日用百货"),
    ("教育", "学费", "学费,学杂费"),
    ("教育", "补课培训", "补课,培训,课程"),
    ("教育", "书籍教材", "书籍,教材,教程,杂志"),
    ("教育", "学习用品", "文具,学习用品"),
    ("教育", "饭卡充值", "饭卡,学校食堂,食堂充值"),
    ("教育", "零花钱", "零花钱,压岁钱,生日红包"),
    ("教育", "知识付费", "知识付费,软件订阅,学习软件"),
    ("医疗", "挂号诊疗", "挂号,门诊,诊疗,治疗"),
    ("医疗", "药品", "买药,药品,药店"),
    ("医疗", "体检", "体检"),
    ("医疗", "眼科眼镜", "眼科,眼镜,配镜"),
    ("医疗", "医疗器械", "医疗器械"),
    ("人情", "红包礼金", "红包,礼金,满月,随礼,压岁钱"),
    ("人情", "白事随礼", "白事,丧事"),
    ("人情", "送礼", "送礼,礼物,慰问"),
    ("人情", "孝敬长辈", "父母,长辈,孝敬"),
    ("人情", "请客", "请客,请吃饭"),
    ("旅游", "酒店住宿", "酒店,住宿,民宿"),
    ("旅游", "机票火车", "机票,高铁,火车"),
    ("旅游", "门票观光", "门票,观光,景区"),
    ("旅游", "旅行团费", "旅行团,团费,国内旅游,长途旅行"),
    ("旅游", "签证", "签证"),
    ("旅游", "当地餐饮交通", "八达通,当地餐饮,旅游餐饮,冰室"),
    ("休闲娱乐", "电影演出", "电影,演出,门票"),
    ("休闲娱乐", "会员订阅", "会员,订阅,AI服务,数字订阅"),
    ("休闲娱乐", "游戏数码", "游戏,数码游戏"),
    ("休闲娱乐", "麻将", "麻将"),
    ("休闲娱乐", "兴趣爱好", "烟花,游艺,3D打印,模型,摄影"),
    ("个人护理", "理发美容", "理发,美容,护肤,生发"),
    ("通讯", "话费", "话费,手机费,流量"),
    ("通讯", "宽带", "宽带,网费"),
    ("运动", "马拉松", "马拉松,半马,全马"),
    ("运动", "报名费", "报名费,赛事活动"),
    ("运动", "运动装备", "跑鞋,运动鞋,运动服,运动装备,佳明"),
    ("运动", "健身", "健身"),
    ("其他", "税金", "税金,补税,税务"),
    ("其他", "投资", "投资"),
    ("其他", "未分类", ""),
]

async def init_user_defaults(user_id: str, db: AsyncSession):
    """初始化或补齐默认分类"""
    result = await db.execute(select(Category).where(Category.user_id == user_id))
    existing = {(item.main_name, item.sub_name) for item in result.scalars().all()}

    categories = [
        Category(user_id=user_id, main_name=m, sub_name=s, keywords=k)
        for m, s, k in DEFAULT_CATEGORIES
        if (m, s) not in existing
    ]
    if not categories:
        return

    db.add_all(categories)
    await db.commit()

@router.get("/categories", response_model=SuccessResponse)
async def get_categories(user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Category).where(Category.user_id == user.id))
    items = result.scalars().all()
    return SuccessResponse(data=[{
        "id": i.id,
        "main_name": i.main_name,
        "sub_name": i.sub_name,
        "keywords": i.keywords
    } for i in items])

@router.post("/categories/init", response_model=SuccessResponse)
async def force_init_categories(user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    await init_user_defaults(user.id, db)
    return SuccessResponse(message="初始分类已生成")

# 成员管理 (Payees)
@router.get("/payees", response_model=SuccessResponse)
async def get_payees(user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Payee).where(Payee.user_id == user.id))
    items = result.scalars().all()
    return SuccessResponse(data=[{"id": i.id, "name": i.name} for i in items])

@router.post("/payees", response_model=SuccessResponse)
async def add_payee(req: ConfigItem, user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    # 检查是否重复
    check = await db.execute(select(Payee).where(Payee.user_id == user.id, Payee.name == req.name))
    if check.scalar():
        return SuccessResponse(message="该成员已存在", success=False)
    
    item = Payee(user_id=user.id, name=req.name)
    db.add(item)
    await db.commit()
    return SuccessResponse(message="添加成功", data={"id": item.id, "name": item.name})

@router.post("/payees", response_model=SuccessResponse)
async def add_payee(req: ConfigItem, user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    # 检查是否重复
    check = await db.execute(select(Payee).where(Payee.user_id == user.id, Payee.name == req.name))
    if check.scalar():
        return SuccessResponse(message="该成员已存在", success=False)
    
    item = Payee(user_id=user.id, name=req.name)
    db.add(item)
    await db.commit()
    return SuccessResponse(message="添加成功", data={"id": item.id, "name": item.name})

@router.delete("/payees/{payee_id}", response_model=SuccessResponse)
async def delete_payee(payee_id: int, user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    await db.execute(delete(Payee).where(Payee.user_id == user.id, Payee.id == payee_id))
    await db.commit()
    return SuccessResponse(message="已删除")

# 资产管理 (Assets)
@router.get("/assets", response_model=SuccessResponse)
async def get_assets(user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Asset).where(Asset.user_id == user.id))
    items = result.scalars().all()
    return SuccessResponse(data=[{"id": i.id, "name": i.name} for i in items])

@router.post("/assets", response_model=SuccessResponse)
async def add_asset(req: ConfigItem, user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    check = await db.execute(select(Asset).where(Asset.user_id == user.id, Asset.name == req.name))
    if check.scalar():
        return SuccessResponse(message="该资产已存在", success=False)
    
    item = Asset(user_id=user.id, name=req.name)
    db.add(item)
    await db.commit()
    return SuccessResponse(message="添加成功", data={"id": item.id, "name": item.name})

@router.delete("/assets/{asset_id}", response_model=SuccessResponse)
async def delete_asset(asset_id: int, user: User = Depends(verify_api_key), db: AsyncSession = Depends(get_db)):
    await db.execute(delete(Asset).where(Asset.user_id == user.id, Asset.id == asset_id))
    await db.commit()
    return SuccessResponse(message="已删除")
