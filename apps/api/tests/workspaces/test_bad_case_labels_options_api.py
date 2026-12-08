"""Workspace badcase label options HTTP contract."""

import httpx
from fastapi import FastAPI
from sqlalchemy import insert

from app.db.models.domain import bad_cases
from app.utils.time import now_shanghai
from tests.workspaces.helpers import (
    access_token,
    bearer,
    create_user,
    insert_member,
    insert_workspace,
)


async def _insert_catalog_case(
    app: FastAPI,
    *,
    case_id: str,
    label: str | None,
) -> None:
    """Insert one canonical public case with its validated label projection."""
    now = now_shanghai()
    async with app.state.database.transaction() as session:
        await session.execute(
            insert(bad_cases).values(
                bad_case_id=case_id,
                workspace_id="ws-default",
                bad_case_session_id=f"session-{case_id}",
                bad_case_type="self",
                object_name="example-object",
                object_type="skill",
                title=f"Case {case_id}",
                bad_case_description="Public catalog case.",
                meta_data={"label": label} if label is not None else {},
                catalog_label=label,
                created_at=now,
                updated_at=now,
            ),
        )


async def test_options_follow_the_workspace_member_read_boundary(
    workspace_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """Members read the label source; outsiders share the 404 semantics."""
    app, client = workspace_client
    database = app.state.database
    workspace_id = await insert_workspace(database, name="Options access")
    viewer_id = await create_user(database, username="options-viewer")
    member_id = await create_user(database, username="options-member")
    admin_id = await create_user(database, username="options-admin")
    outsider_id = await create_user(database, username="options-outsider")
    await insert_member(database, workspace_id=workspace_id, user_id=viewer_id, role="viewer")
    await insert_member(database, workspace_id=workspace_id, user_id=member_id, role="member")
    await insert_member(database, workspace_id=workspace_id, user_id=admin_id, role="space_admin")

    viewer = await client.get(
        f"/api/workspaces/{workspace_id}/bad-case-labels/options",
        headers=bearer(access_token(app, user_id=viewer_id)),
    )
    member = await client.get(
        f"/api/workspaces/{workspace_id}/bad-case-labels/options",
        headers=bearer(access_token(app, user_id=member_id)),
    )
    admin = await client.get(
        f"/api/workspaces/{workspace_id}/bad-case-labels/options",
        headers=bearer(access_token(app, user_id=admin_id)),
    )
    hidden = await client.get(
        f"/api/workspaces/{workspace_id}/bad-case-labels/options",
        headers=bearer(access_token(app, user_id=outsider_id)),
    )

    assert viewer.status_code == 200
    assert member.status_code == 200
    assert admin.status_code == 200
    assert viewer.json() == {"items": []}
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "WORKSPACE_NOT_FOUND"


async def test_options_are_deduplicated_sorted_and_counted(
    workspace_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """One row per distinct catalog label carrying its public case count."""
    app, client = workspace_client
    database = app.state.database
    workspace_id = await insert_workspace(database, name="Options ordering")
    member_id = await create_user(database, username="ordering-member")
    await insert_member(database, workspace_id=workspace_id, user_id=member_id, role="member")
    await _insert_catalog_case(app, case_id="case-tools-a", label="tool-use")
    await _insert_catalog_case(app, case_id="case-tools-b", label="tool-use")
    await _insert_catalog_case(app, case_id="case-api", label="api-regression")
    await _insert_catalog_case(app, case_id="case-null", label=None)

    response = await client.get(
        f"/api/workspaces/{workspace_id}/bad-case-labels/options",
        headers=bearer(access_token(app, user_id=member_id)),
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {"label": "api-regression", "count": 1},
            {"label": "tool-use", "count": 2},
        ],
    }


async def test_options_keep_case_variant_labels_distinct(
    workspace_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """Labels differing only in case are distinct contract values, never one row."""
    app, client = workspace_client
    database = app.state.database
    workspace_id = await insert_workspace(database, name="Options case variants")
    member_id = await create_user(database, username="case-variant-member")
    await insert_member(database, workspace_id=workspace_id, user_id=member_id, role="member")
    await _insert_catalog_case(app, case_id="case-review-upper-a", label="Review")
    await _insert_catalog_case(app, case_id="case-review-upper-b", label="Review")
    await _insert_catalog_case(app, case_id="case-review-lower", label="review")

    response = await client.get(
        f"/api/workspaces/{workspace_id}/bad-case-labels/options",
        headers=bearer(access_token(app, user_id=member_id)),
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {"label": "Review", "count": 2},
            {"label": "review", "count": 1},
        ],
    }


async def test_options_stay_read_only_over_label_rule_changes(
    workspace_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """Saving rules never feeds back into options; only public facts count."""
    app, client = workspace_client
    database = app.state.database
    workspace_id = await insert_workspace(database, name="Options read only")
    admin_id = await create_user(database, username="options-writer", role="admin")
    headers = bearer(access_token(app, user_id=admin_id, role="admin"))
    await _insert_catalog_case(app, case_id="case-review", label="review")

    before = await client.get(
        f"/api/workspaces/{workspace_id}/bad-case-labels/options",
        headers=headers,
    )
    saved = await client.put(
        f"/api/workspaces/{workspace_id}/bad-case-labels",
        headers=headers,
        json={"items": ["review", "ghost-label"]},
    )
    after = await client.get(
        f"/api/workspaces/{workspace_id}/bad-case-labels/options",
        headers=headers,
    )

    assert before.json() == {"items": [{"label": "review", "count": 1}]}
    assert saved.status_code == 200
    assert saved.json()["items"] == ["ghost-label", "review"]
    assert after.json() == {"items": [{"label": "review", "count": 1}]}
