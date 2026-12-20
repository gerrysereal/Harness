from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import get_db
from app.main import create_app


async def test_conversations_crud_search_and_idor(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    test_app = create_app()

    async def _override_db():  # type: ignore[no-untyped-def]
        async with db_session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = _override_db
    transport = ASGITransport(app=test_app)

    async with (
        AsyncClient(transport=transport, base_url="http://test") as user_a,
        AsyncClient(transport=transport, base_url="http://test") as user_b,
    ):
        a = await user_a.post(
            "/auth/signup",
            json={"email": "a@example.com", "password": "Password123!", "display_name": "User A"},
        )
        b = await user_b.post(
            "/auth/signup",
            json={"email": "b@example.com", "password": "Password123!", "display_name": "User B"},
        )
        csrf_a = a.json()["csrf_token"]
        csrf_b = b.json()["csrf_token"]

        created = await user_a.post(
            "/conversations",
            json={"title": "Rencana Proyek"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert created.status_code == 201
        conv_id = created.json()["id"]

        msg = await user_a.post(
            f"/conversations/{conv_id}/messages",
            json={"role": "user", "content": "Pesan pertama"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert msg.status_code == 201

        # Search works for User A
        found = await user_a.get("/conversations", params={"q": "Proyek"})
        assert len(found.json()) == 1

        # User B cannot read, list messages, update, or delete User A's conversation (no IDOR)
        assert (await user_b.get(f"/conversations/{conv_id}")).status_code == 404
        assert (await user_b.get(f"/conversations/{conv_id}/messages")).status_code == 404
        assert (
            await user_b.patch(
                f"/conversations/{conv_id}",
                json={"title": "Dibajak"},
                headers={"X-CSRF-Token": csrf_b},
            )
        ).status_code == 404
        assert (
            await user_b.delete(f"/conversations/{conv_id}", headers={"X-CSRF-Token": csrf_b})
        ).status_code == 404

        # User A can rename and delete
        renamed = await user_a.patch(
            f"/conversations/{conv_id}",
            json={"title": "Rencana Final"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "Rencana Final"
        assert (
            await user_a.delete(f"/conversations/{conv_id}", headers={"X-CSRF-Token": csrf_a})
        ).status_code == 204
