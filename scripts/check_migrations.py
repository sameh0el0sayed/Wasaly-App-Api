"""Fail fast when models and migrations differ (C-20261214-11).

static (build, no DB): unique revision ids, one head, every revision reachable.
db (deploy, after 'alembic upgrade head'): every model table/column exists in the database.
"""
import ast
import asyncio
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
VERSIONS = ROOT / "alembic" / "versions"


def static() -> None:
    revs: dict[str, str] = {}
    downs: dict[str, object] = {}
    for f in sorted(VERSIONS.glob("*.py")):
        vals = {}
        for node in ast.parse(f.read_text()).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ("revision", "down_revision"):
                vals[node.targets[0].id] = ast.literal_eval(node.value)
        rev = vals.get("revision")
        if not rev:
            continue
        if rev in revs:
            sys.exit(f"MIGRATION CHECK FAILED: revision {rev} is used by {revs[rev]} and {f.name}")
        revs[rev], downs[rev] = f.name, vals.get("down_revision")
    parents = set()
    for d in downs.values():
        parents.update(d if isinstance(d, (tuple, list)) else [d])
    heads = [r for r in revs if r not in parents]
    if len(heads) != 1:
        sys.exit(f"MIGRATION CHECK FAILED: expected one head, found {heads}")
    missing = [d for d in parents if d and d not in revs]
    if missing:
        sys.exit(f"MIGRATION CHECK FAILED: unknown down_revision {missing}")
    print(f"migrations ok: {len(revs)} revisions, head {heads[0]}")


async def db() -> None:
    import sqlalchemy as sa

    from app import models  # noqa: F401  (registers every table)
    from app.database import Base, engine

    def compare(conn):
        insp = sa.inspect(conn)
        tables = set(insp.get_table_names())
        gaps = []
        for t in Base.metadata.sorted_tables:
            if t.name not in tables:
                gaps.append(f"table {t.name}")
                continue
            have = {c["name"] for c in insp.get_columns(t.name)}
            gaps += [f"{t.name}.{c.name}" for c in t.columns if c.name not in have]
        return gaps

    async with engine.connect() as conn:
        gaps = await conn.run_sync(compare)
    await engine.dispose()
    if gaps:
        sys.exit("SCHEMA CHECK FAILED: model columns missing in the database: " + ", ".join(gaps))
    print("schema ok: models match the database")


if __name__ == "__main__":
    asyncio.run(db()) if sys.argv[1:] == ["db"] else static()
