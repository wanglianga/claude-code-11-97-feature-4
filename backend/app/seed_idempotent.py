"""容器入口使用的幂等初始化：表不存在时建表并写入种子数据，不删除既有数据。"""
from app.database import Base, SessionLocal, engine
from app import models  # noqa: F401
from app.seed import seed_all


def _ensure_enum_values() -> None:
    """旧卷升级：已存在的 user_role 枚举类型可能缺少新增的 closer 值。"""
    with engine.begin() as conn:
        exists = conn.exec_driver_sql(
            "SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
            "WHERE n.nspname = current_schema() AND t.typname = 'user_role'"
        ).first()
        if exists:
            conn.exec_driver_sql("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'closer'")


def main() -> None:
    _ensure_enum_values()
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_all(db)
    finally:
        db.close()
    print("幂等初始化完成")


if __name__ == "__main__":
    main()
